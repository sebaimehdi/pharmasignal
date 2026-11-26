"""Évaluation de l'IA sur le jeu eval/jeu_evaluation.yaml.

Mesures :
- Qualification « connu » : rappel (effets décrits reconnus comme connus) et taux de faux « connu »
  sur les contrôles négatifs. Les similarités sont aussi affichées pour CALIBRER les seuils.
- Recherche RAG : hit@3 (un passage attendu parmi les 3 premiers) et MRR (rang moyen inverse).
- Génération (option --generation N) : temps de réponse et présence de citations [n].

Les résultats sont écrits dans eval/resultats.json (preuve pour le dossier).

Usage : python -m pharmasignal.ia.evaluate [--generation 3]
"""
from __future__ import annotations

import argparse
import json
import logging
import statistics
import time
import unicodedata
from pathlib import Path

import yaml

from pharmasignal.config import ROOT
from pharmasignal.ia.qualify import SEUIL_A_VERIFIER, SEUIL_CONNU, check_effects
from pharmasignal.ia.rag import RagAssistant

log = logging.getLogger("pharmasignal.ia")
EVAL_FILE = ROOT / "eval" / "jeu_evaluation.yaml"


def _fold(t: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", t.lower()) if unicodedata.category(c) != "Mn")


def evaluate_known_effects(store, embedder, positives, negatives) -> dict:
    pos = check_effects(store, embedder, [tuple(p) for p in positives])
    neg = check_effects(store, embedder, [tuple(n) for n in negatives])
    # Calibrage : plus petit seuil qui ne produit AUCUN faux « connu » sur les contrôles négatifs
    seuil_conseille = round(max((r["similarite"] for r in neg), default=0.0) + 0.005, 3)
    rappel_seuil_conseille = (sum(r["similarite"] >= seuil_conseille for r in pos) / len(pos)) if pos else 0.0
    recall = sum(r["statut"] == "connu" for r in pos) / len(pos) if pos else 0.0
    false_known = sum(r["statut"] == "connu" for r in neg) / len(neg) if neg else 0.0
    return {
        "seuils": {"connu": SEUIL_CONNU, "a_verifier": SEUIL_A_VERIFIER},
        "seuil_connu_conseille": seuil_conseille,
        "rappel_avec_seuil_conseille": round(rappel_seuil_conseille, 3),
        "rappel_effets_connus": round(recall, 3),
        "taux_faux_connus": round(false_known, 3),
        "similarite_mediane_positifs": round(statistics.median(r["similarite"] for r in pos), 3) if pos else None,
        "similarite_mediane_negatifs": round(statistics.median(r["similarite"] for r in neg), 3) if neg else None,
        "detail": [{"molecule": r["faers_name"], "effet": r["reaction_pt"], "attendu": att,
                    "statut": r["statut"], "similarite": round(r["similarite"], 3), "preuve": r["passage"]}
                   for att, rows in (("connu", pos), ("absent", neg)) for r in rows],
    }


def evaluate_retrieval(assistant: RagAssistant, questions) -> dict:
    hits, rr, detail = 0, 0.0, []
    for q in questions:
        molecule = assistant.detect_molecule(q["question"])
        sources = assistant.retrieve(q["question"], molecule)
        rank = next((i for i, s in enumerate(sources, 1)
                     if any(k in _fold(s.get("text", "")) for k in q["attendu"])), None)
        hits += rank is not None
        rr += 1 / rank if rank else 0
        detail.append({"question": q["question"], "molecule_detectee": molecule, "rang": rank})
    n = len(questions) or 1
    return {"hit_at_3": round(hits / n, 3), "mrr": round(rr / n, 3), "detail": detail}


def evaluate_generation(assistant: RagAssistant, questions, n: int) -> dict:
    times, cited = [], 0
    for q in questions[:n]:
        t0 = time.perf_counter()
        answer = assistant.ask(q["question"])
        times.append(time.perf_counter() - t0)
        cited += "[" in answer.text
    return {"questions": len(times), "temps_moyen_s": round(statistics.mean(times), 1) if times else None,
            "taux_reponses_citant_une_source": round(cited / len(times), 3) if times else None}


def run(store, embedder, assistant, generation: int = 0, path: Path = EVAL_FILE) -> dict:
    cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
    results = {"modele_embeddings": embedder.name,
               "qualification": evaluate_known_effects(store, embedder, cfg["effets_connus"],
                                                       cfg["effets_absents"]),
               "recherche": evaluate_retrieval(assistant, cfg["questions"])}
    if generation:
        results["generation"] = evaluate_generation(assistant, cfg["questions"], generation)
    return results


def embedder_name(assistant) -> str:
    return getattr(assistant.embedder, "name", "?")


def main() -> None:
    from pharmasignal.ia.rag import build_default

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # sinon une ligne par requête Qdrant
    parser = argparse.ArgumentParser()
    parser.add_argument("--calibrer", action="store_true",
                        help="Écrit le seuil conseillé dans eval/seuils.json (utilisé ensuite par qualify)")
    parser.add_argument("--generation", type=int, default=0, help="Nombre de questions à faire rédiger par le LLM")
    args = parser.parse_args()
    assistant = build_default()
    results = run(assistant.store, assistant.embedder, assistant, args.generation)
    out = ROOT / "eval" / "resultats.json"
    out.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    q, r = results["qualification"], results["recherche"]
    pos, neg = q["similarite_mediane_positifs"], q["similarite_mediane_negatifs"]
    print(f"\nQualification : rappel {q['rappel_effets_connus']:.0%} | faux « connu » {q['taux_faux_connus']:.0%}"
          f" | similarité médiane positifs {pos} / négatifs {neg}")
    print(f"Calibrage     : seuil « connu » conseillé {q['seuil_connu_conseille']} "
          f"-> rappel {q['rappel_avec_seuil_conseille']:.0%} sans faux « connu »")
    if args.calibrer:
        from pharmasignal.ia.qualify import SEUILS_FILE

        connu = q["seuil_connu_conseille"]
        seuils = {"connu": connu, "a_verifier": round(connu - 0.10, 3), "modele": embedder_name(assistant),
                  "source": "eval/jeu_evaluation.yaml (max des contrôles négatifs + 0,005)"}
        SEUILS_FILE.write_text(json.dumps(seuils, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Seuils écrits : {SEUILS_FILE} -> relancer « python -m pharmasignal.ia.qualify »")
    print(f"Recherche RAG : hit@3 {r['hit_at_3']:.0%} | MRR {r['mrr']}")
    if "generation" in results:
        g = results["generation"]
        cites = g["taux_reponses_citant_une_source"]
        print(f"Génération    : {g['temps_moyen_s']} s par réponse | citations {cites:.0%}")
    print("\nDétail des effets mal classés :")
    for d in q["detail"]:
        ok = (d["statut"] == "connu") == (d["attendu"] == "connu")
        if not ok:
            print(f"  {d['molecule']:14s} {d['effet']:25s} attendu={d['attendu']:6s} obtenu={d['statut']:12s} "
                  f"sim={d['similarite']} -> {(d['preuve'] or '')[:70]}")
    print(f"\nRésultats complets : {out}")


if __name__ == "__main__":
    main()
