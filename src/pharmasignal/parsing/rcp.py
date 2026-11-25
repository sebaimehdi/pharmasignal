"""Extraction du texte d'un RCP et découpage en rubriques officielles (1 à 12).

Deux formats d'entrée :
- fiche HTML de la BDPM : contient un sommaire, le RCP, puis la notice patient ;
- PDF « product information » de l'EMA : annexe I (RCP), puis annexes II et III (notice).

Le découpage repose sur la numérotation officielle des rubriques (4.3, 4.4, 4.8…),
identique dans tous les RCP européens. Pour ne pas confondre une rubrique avec une liste
numérotée à l'intérieur du texte (« 1. Nausées »), on impose que les numéros soient croissants,
et on ne garde que les numéros qui existent dans le plan type d'un RCP.
"""
from __future__ import annotations

import io
import re
import unicodedata
from dataclasses import dataclass

# Plan type d'un RCP (directive 2001/83/CE, modèle QRD)
KNOWN_SECTIONS = (
    ["1", "2", "3", "4"] + [f"4.{i}" for i in range(1, 10)]
    + ["5", "5.1", "5.2", "5.3", "6"] + [f"6.{i}" for i in range(1, 7)]
    + ["7", "8", "9", "10", "11", "12"]
)
ORDER = {code: i for i, code in enumerate(KNOWN_SECTIONS)}

# Un titre de rubrique commence par une MAJUSCULE : « 4.8. Effets indésirables », « 5. PROPRIETES… ».
# Cela écarte les lignes de dosage comme « 5 mg, comprimé » ou « 10 mg » (minuscule après le nombre).
HEADING_RE = re.compile(r"^\s*(\d{1,2}(?:\.\d)?)\.?\s+([A-ZÀ-ÝŒ].{1,150})$")


@dataclass(frozen=True)
class Section:
    code: str
    title: str
    content: str


def _fold(txt: str) -> str:
    """Majuscules sans accents, pour comparer des libellés."""
    return "".join(c for c in unicodedata.normalize("NFD", txt.upper()) if unicodedata.category(c) != "Mn")


def html_to_text(html: str | bytes) -> str:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "nav", "header", "footer"]):
        tag.decompose()
    lines = [re.sub(r"\s+", " ", line).strip() for line in soup.get_text("\n").splitlines()]
    lines = [line for line in lines if line]
    # Puces Word isolées sur leur ligne (« · ») : rattachées à l'élément de liste qui suit
    out: list[str] = []
    bullet = False
    for line in lines:
        if line in {"·", "•", "-", "o", "§"}:
            bullet = True
            continue
        out.append(f"• {line}" if bullet else line)
        bullet = False
    return "\n".join(out)


def extract_bdpm_rcp(html: str | bytes) -> str | None:
    """Fiche BDPM (site refondu) : le RCP est dans l'onglet `tabpanel-rcp-panel`.

    La page contient aussi les onglets « Fiche info », « Notice » et « Bon usage » : lire
    uniquement l'onglet RCP évite de les mélanger. Le sommaire latéral (<nav>) est retiré.
    Renvoie None si la page n'a pas cet onglet (médicament sans RCP publié sur la BDPM).
    """
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    panel = soup.find(id="tabpanel-rcp-panel")
    if panel is None:
        return None
    for tag in panel.find_all(["nav", "script", "style", "button"]):
        tag.decompose()
    for tip in panel.find_all(class_="fr-tooltip"):  # « Redirection vers le haut de page »
        tip.decompose()
    return html_to_text(str(panel))


def pdf_to_text(data: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    lines = []
    for page in reader.pages:
        for line in (page.extract_text() or "").splitlines():
            line = re.sub(r"\s+", " ", line).strip()
            if line:
                lines.append(line)
    return "\n".join(lines)


def extract_smpc(text: str) -> str:
    """Isole le RCP : retire ce qui précède et la notice / les annexes qui suivent."""
    folded = _fold(text)
    start = folded.find("RESUME DES CARACTERISTIQUES DU PRODUIT")
    start = 0 if start < 0 else start
    end_markers = [
        r"\nANNEXE II\b",                       # PDF EMA : fin de l'annexe I
        r"\nNOTICE\s*:\s*INFORMATION",          # début de la notice patient
        r"\nSOMMAIRE DE LA NOTICE",             # fiche BDPM
        r"\nNOTICE\n",
    ]
    end = len(text)
    for pattern in end_markers:
        m = re.search(pattern, folded[start:])
        if m:
            end = min(end, start + m.start())
    return text[start:end]


def _best_heading_sequence(cands: list[tuple[int, str, str]]) -> list[tuple[int, str, str]]:
    """Plus longue suite de titres à numéros strictement croissants (programmation dynamique).

    Une ligne parasite (par ex. un titre de sommaire ou une ligne mal reconnue) est simplement
    écartée si la garder empêcherait de reconnaître davantage de vraies rubriques.
    À longueur égale, on préfère les occurrences les plus tardives (le texte réel suit le sommaire).
    """
    n = len(cands)
    best_len = [1] * n
    prev = [-1] * n
    for i in range(n):
        for j in range(i):
            if ORDER[cands[j][1]] < ORDER[cands[i][1]] and best_len[j] + 1 >= best_len[i]:
                best_len[i], prev[i] = best_len[j] + 1, j
    if not n:
        return []
    end = max(range(n), key=lambda i: (best_len[i], i))
    seq = []
    while end != -1:
        seq.append(cands[end])
        end = prev[end]
    return seq[::-1]


def parse_sections(smpc_text: str) -> list[Section]:
    """Découpe le RCP en rubriques officielles (1 à 12)."""
    lines = smpc_text.splitlines()
    cands = [
        (i, m.group(1), m.group(2).strip())
        for i, line in enumerate(lines)
        if (m := HEADING_RE.match(line)) and m.group(1) in ORDER
    ]
    heads = _best_heading_sequence(cands)
    sections = []
    for k, (i, code, title) in enumerate(heads):
        stop = heads[k + 1][0] if k + 1 < len(heads) else len(lines)
        sections.append(Section(code, title, "\n".join(lines[i + 1:stop]).strip()))
    return sections


def find_ema_slug(html: str | bytes) -> str | None:
    """Fiche BDPM d'un médicament européen : retrouve le nom du produit dans le lien vers l'EMA.

    Ex. « https://www.ema.europa.eu/fr/medicines/human/EPAR/rivaroxaban-viatris »
    -> « rivaroxaban-viatris ».
    """
    text = html.decode("utf-8", "ignore") if isinstance(html, bytes) else html
    for pattern in (
        r"ema\.europa\.eu/[^\"'\s]*?/EPAR/([a-z0-9-]+)",
        r"ema\.europa\.eu/[^\"'\s]*?/documents/product-information/([a-z0-9-]+?)-epar-product-information",
    ):
        m = re.search(pattern, text, flags=re.IGNORECASE)
        if m:
            return m.group(1).lower()
    return None


def has_adverse_effects_section(sections: list[Section]) -> bool:
    return any(s.code == "4.8" and len(s.content) > 50 for s in sections)
