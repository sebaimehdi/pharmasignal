"""Tests de l'IA : découpage, indexation Qdrant, qualification connu / nouveau, assistant RAG.
Qdrant tourne en mémoire, les modèles sont simulés (tests/fake_models.py)."""
import pytest

from pharmasignal.ia import index_rcp
from pharmasignal.ia.index_rcp import LINES, PASSAGES, build_index, split_lines, split_passages
from pharmasignal.ia.qualify import check_effects, statut
from pharmasignal.ia.rag import RagAssistant
from pharmasignal.ia.vectorstore import VectorStore
from tests.fake_models import FakeEmbedder, FakeLLM

RCP = [
    {"faers_name": "METFORMIN", "cis": "61052830", "denomination": "GLUCOPHAGE 1000 mg", "source": "bdpm",
     "url": "https://bdpm/61052830", "section_code": "4.8",
     "content": "Fréquent :\n• Diminution/carence en vitamine B12 (voir rubrique 4.4)\n"
                "Très rare :\n• Acidose lactique (voir rubrique 4.4)\n• Nausées, vomissements, diarrhée"},
    {"faers_name": "METFORMIN", "cis": "61052830", "denomination": "GLUCOPHAGE 1000 mg", "source": "bdpm",
     "url": "https://bdpm/61052830", "section_code": "4.3",
     "content": "Insuffisance rénale sévère. Acidocétose diabétique."},
    {"faers_name": "SEMAGLUTIDE", "cis": "63210923", "denomination": "OZEMPIC 1 mg", "source": "ema",
     "url": "https://ema/ozempic", "section_code": "4.8",
     "content": "Nausées très fréquentes.\nPancréatite aiguë : peu fréquent."},
]


@pytest.fixture
def indexed(monkeypatch):
    monkeypatch.setattr(index_rcp, "load_reference_sections", lambda conn: RCP)
    store, emb = VectorStore.in_memory(), FakeEmbedder()
    stats = build_index(None, store, emb)
    return store, emb, stats


def test_split_lines_one_effect_per_line():
    lines = split_lines(RCP[0]["content"])
    assert "Acidose lactique (voir rubrique 4.4)" in lines
    assert "Fréquent :" not in lines            # trop court, pas un effet


def test_split_lines_splits_enumerations():
    lines = split_lines("• Nausées, vomissements, diarrhée et perte d'appétit (voir rubrique 4.4)")
    for effet in ["vomissements", "diarrhée", "perte d'appétit"]:
        assert effet in lines                   # un effet isolé n'est plus « dilué » dans une liste


def test_split_lines_rejoins_cut_words_but_not_complete_lines():
    lines = split_lines("réactions anaphylactiq\nues et angio-œdème\nAcidose lactique.\nPrurit")
    assert "réactions anaphylactiq ues et angio-œdème" in lines   # mot coupé par le PDF, recollé
    assert "Acidose lactique. Prurit" not in lines                # ligne complète : pas de recollage


def test_split_lines_drops_frequency_labels():
    lines = split_lines("Très fréquent :\nFréquence indéterminée\nCéphalées")
    assert lines == ["Céphalées"]


def test_split_passages_overlap_and_cover_text():
    text = "\n".join(f"Ligne {i} " + "x" * 60 for i in range(40))
    parts = split_passages(text, size=800, overlap=150)
    assert len(parts) > 1 and all(len(p) <= 800 for p in parts)
    assert parts[0][-50:] in text and "Ligne 39" in parts[-1]


def test_index_lines_only_from_48_and_44(indexed):
    store, _, stats = indexed
    attendu = len(split_lines(RCP[0]["content"])) + len(split_lines(RCP[2]["content"]))
    assert stats["lignes"] == attendu           # metformine 4.8 + sémaglutide 4.8 ; la 4.3 est exclue
    assert stats["passages"] == 3               # un passage par rubrique (textes courts)
    hits = store.search(LINES, FakeEmbedder().embed(["acidose"])[0], limit=10, section_code="4.3")
    assert hits == []


def test_known_effect_is_found_across_languages(indexed):
    store, emb, _ = indexed
    [r] = check_effects(store, emb, [("METFORMIN", "lactic acidosis")])  # anglais FAERS -> français RCP
    assert r["statut"] == "connu"
    assert "Acidose lactique" in r["passage"] and r["section_code"] == "4.8"  # la preuve est conservée


def test_search_is_restricted_to_the_molecule(indexed):
    store, emb, _ = indexed
    r = check_effects(store, emb, [("METFORMIN", "pancreatitis"), ("SEMAGLUTIDE", "pancreatitis")])
    assert r[0]["statut"] == "non_retrouve"     # pas de fuite d'une molécule à l'autre
    assert r[1]["statut"] == "connu"


def test_statut_thresholds():
    assert statut(0.80, 0.7, 0.5) == "connu" and statut(0.55, 0.7, 0.5) == "a_verifier"
    assert statut(0.20, 0.7, 0.5) == "non_retrouve"


def test_rag_detects_molecule_filters_and_cites(indexed):
    store, emb, _ = indexed
    llm = FakeLLM()
    rag = RagAssistant(store, emb, llm, aliases={"METFORMINE": "METFORMIN", "GLUCOPHAGE": "METFORMIN",
                                                 "OZEMPIC": "SEMAGLUTIDE"})
    answer = rag.ask("Le Glucophage peut-il provoquer une acidose ?")
    assert answer.molecule == "METFORMIN"
    assert answer.sources and all(s["faers_name"] == "METFORMIN" for s in answer.sources)
    assert answer.sources[0]["section_code"] == "4.8"                 # le passage le plus pertinent
    user_msg = llm.last_messages[1]["content"]
    assert "[1] GLUCOPHAGE 1000 mg" in user_msg and "Question : Le Glucophage" in user_msg
    assert "UNIQUEMENT" in llm.last_messages[0]["content"]          # consigne anti-invention
    assert answer.text.startswith("Oui,")


def test_rag_without_molecule_searches_everything(indexed):
    store, emb, _ = indexed
    rag = RagAssistant(store, emb, FakeLLM(), aliases={})
    answer = rag.ask("Quels médicaments peuvent provoquer une pancréatite ?")
    assert answer.molecule is None and answer.sources[0]["faers_name"] == "SEMAGLUTIDE"


def test_collections_exist(indexed):
    store, _, _ = indexed
    assert store.client.collection_exists(LINES) and store.client.collection_exists(PASSAGES)


def test_evaluation_metrics(indexed, tmp_path):
    from pharmasignal.ia.evaluate import run

    store, emb, _ = indexed
    cfg = tmp_path / "eval.yaml"
    cfg.write_text("""
effets_connus: [[METFORMIN, lactic acidosis], [SEMAGLUTIDE, pancreatitis], [METFORMIN, rash]]
effets_absents: [[SEMAGLUTIDE, lactic acidosis]]
questions:
  - {question: "Le Glucophage provoque-t-il une acidose ?", attendu: [acidose]}
  - {question: "Ozempic et pancréatite ?", attendu: [pancreatite]}
""", encoding="utf-8")
    rag = RagAssistant(store, emb, FakeLLM(), aliases={"GLUCOPHAGE": "METFORMIN", "OZEMPIC": "SEMAGLUTIDE"})
    res = run(store, emb, rag, generation=1, path=cfg)
    q = res["qualification"]
    assert q["rappel_effets_connus"] == round(2 / 3, 3)   # « rash » absent du RCP de test -> non reconnu
    assert q["taux_faux_connus"] == 0.0
    assert res["recherche"]["hit_at_3"] == 1.0 and res["recherche"]["mrr"] == 1.0
    assert res["generation"]["taux_reponses_citant_une_source"] == 1.0


def test_excipient_lines_are_not_effects():
    from pharmasignal.ia.index_rcp import is_excipient
    assert is_excipient("un déficit total en lactase ou un syndrome de malabsorption du glucose")
    assert not is_excipient("Acidose lactique (voir rubrique 4.4)")
    assert split_lines("Ce médicament contient du lactose.\nPrurit") == ["Prurit"]


def test_thresholds_read_from_calibration_file(tmp_path, monkeypatch):
    import json

    from pharmasignal.ia import qualify
    f = tmp_path / "seuils.json"
    f.write_text(json.dumps({"connu": 0.7, "a_verifier": 0.6}))
    monkeypatch.setattr(qualify, "SEUILS_FILE", f)
    monkeypatch.delenv("SEUIL_CONNU", raising=False)
    monkeypatch.delenv("SEUIL_A_VERIFIER", raising=False)
    assert qualify._load_thresholds() == (0.7, 0.6)
    monkeypatch.setenv("SEUIL_CONNU", "0.8")                  # la variable d'environnement prime
    assert qualify._load_thresholds()[0] == 0.8
