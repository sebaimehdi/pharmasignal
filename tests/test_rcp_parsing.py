from pathlib import Path

from pharmasignal.ingestion.rcp import ema_candidates, ema_product_name
from pharmasignal.parsing.rcp import (
    extract_bdpm_rcp,
    extract_smpc,
    find_ema_slug,
    has_adverse_effects_section,
    html_to_text,
    parse_sections,
    pdf_to_text,
)
from tests.rcp_fixtures import BDPM_HTML, FICHE_SANS_RCP, ema_pdf


def sections_of(text):
    return {s.code: s for s in parse_sections(extract_smpc(text))}


def test_bdpm_html_sections_ignore_summary_and_leaflet():
    secs = sections_of(html_to_text(BDPM_HTML))
    assert list(secs) == ["1", "2", "4", "4.1", "4.3", "4.4", "4.8", "4.9", "5"]
    assert "Acidocétose" in secs["4.3"].content
    # Le sommaire (titres sans contenu) n'a pas été retenu : la 4.8 a bien son texte
    assert "acidose lactique" in secs["4.8"].content
    # Les listes numérotées dans la 4.8 ne sont pas prises pour des rubriques
    assert "1. Nausées" in secs["4.8"].content
    # La notice patient n'est pas mélangée au RCP
    assert "Qu'est-ce que" not in secs["5"].content
    assert "var x" not in html_to_text(BDPM_HTML)  # scripts retirés


def test_page_without_smpc_has_no_adverse_effects_section():
    secs = parse_sections(extract_smpc(html_to_text(FICHE_SANS_RCP)))
    assert not has_adverse_effects_section(secs)


def test_ema_pdf_keeps_annex_i_only():
    secs = sections_of(pdf_to_text(ema_pdf()))
    assert "4.8" in secs and "Pancréatite" in secs["4.8"].content
    assert "4.4" in secs
    assert "NOTICE" not in secs["5"].content and "ANNEXE II" not in secs["5"].content


def test_ema_product_name():
    assert ema_product_name("OZEMPIC 0,25 mg, solution injectable en stylo prérempli") == "ozempic"
    assert ema_product_name("ELIQUIS 5 mg, comprimé pelliculé") == "eliquis"


# --- Page réelle de la BDPM (GLUCOPHAGE 1000 mg, téléchargée le 25/11/2026, Licence Ouverte Etalab) ---
REAL_PAGE = Path(__file__).parent / "data" / "bdpm_glucophage_1000.html"


def test_real_bdpm_page_all_official_sections():
    secs = {s.code: s for s in parse_sections(extract_bdpm_rcp(REAL_PAGE.read_bytes()))}
    assert len(secs) == 30 and list(secs)[0] == "1" and list(secs)[-1] == "12"
    assert has_adverse_effects_section(list(secs.values()))
    assert "Acidose lactique" in secs["4.8"].content
    assert "• Hypersensibilité à la metformine" in secs["4.3"].content  # puce rattachée
    # Ni la fiche info, ni la notice patient ne débordent dans le RCP
    assert "QUELS SONT LES EFFETS" not in secs["12"].content
    assert "Redirection vers le haut de page" not in secs["4.8"].content


def test_page_without_rcp_tab_returns_none():
    assert extract_bdpm_rcp(FICHE_SANS_RCP) is None


def test_dosage_lines_are_not_mistaken_for_sections():
    # Cas réel MONTELUKAST TEVA : « 5 mg » était pris pour la rubrique 5
    text = "\n".join([
        "1. DENOMINATION DU MEDICAMENT", "Montélukast Teva", "5 mg, comprimé à croquer",
        "2. COMPOSITION QUALITATIVE ET QUANTITATIVE", "10 mg de montélukast",
        "4. DONNEES CLINIQUES", "4.8. Effets indésirables",
        "Céphalées, douleurs abdominales. Cauchemars, agitation, troubles neuropsychiatriques.",
        "5. PROPRIETES PHARMACOLOGIQUES", "Antagoniste des leucotriènes.",
    ])
    codes = [s.code for s in parse_sections(text)]
    assert codes == ["1", "2", "4", "4.8", "5"]


def test_stray_heading_is_skipped_by_best_sequence():
    # Une ligne parasite « 10. ... » en majuscules ne doit pas bloquer les vraies rubriques
    text = "\n".join([
        "1. DENOMINATION", "X", "10. Comprimés par boîte", "2. COMPOSITION", "Y",
        "4.8. Effets indésirables", "Z" * 60, "5. PROPRIETES", "W",
    ])
    assert [s.code for s in parse_sections(text)] == ["1", "2", "4.8", "5"]


def test_find_ema_slug_and_candidates():
    html = b'<a href="https://www.ema.europa.eu/fr/medicines/human/EPAR/rivaroxaban-viatris">RCP</a>'
    assert find_ema_slug(html) == "rivaroxaban-viatris"
    riva = "RIVAROXABAN VIATRIS 10 mg, comprimé"
    assert ema_candidates(riva, html) == ["rivaroxaban-viatris", "rivaroxaban"]  # le lien passe en premier
    assert ema_candidates(riva, b"") == ["rivaroxaban", "rivaroxaban-viatris"]
    assert ema_candidates("ELIQUIS 5 mg, comprimé", b"") == ["eliquis"]
