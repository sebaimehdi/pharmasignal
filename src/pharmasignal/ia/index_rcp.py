"""Indexation des RCP dans Qdrant (base vectorielle).

Deux collections, pour deux usages :
- `rcp_lignes`   : chaque LIGNE des rubriques 4.8 (effets indésirables) et 4.4 (mises en garde).
                   Une ligne = souvent un effet (« • Acidose lactique (voir rubrique 4.4) »).
                   Sert à vérifier si un effet déclaré est déjà connu (comparaison fine).
- `rcp_passages` : des PASSAGES d'environ 800 caractères des rubriques cliniques (4.1 à 4.9).
                   Sert à l'assistant RAG (il faut du contexte pour rédiger une réponse).

On indexe le RCP de référence de chaque molécule (gold.rcp_adverse_effects) : les génériques
reprenant le RCP du princeps, indexer les 5 RCP d'une molécule ne ferait que dupliquer le texte.

Usage : python -m pharmasignal.ia.index_rcp
"""
from __future__ import annotations

import logging
import re
import uuid

import psycopg

from pharmasignal.ia.models import Embedder
from pharmasignal.ia.vectorstore import VectorStore

log = logging.getLogger("pharmasignal.ia")

LINES = "rcp_lignes"
PASSAGES = "rcp_passages"
LINE_SECTIONS = ("4.8", "4.4")
PASSAGE_SECTIONS = ("4.1", "4.2", "4.3", "4.4", "4.5", "4.6", "4.7", "4.8", "4.9")
SECTION_TITLES = {"4.1": "Indications", "4.2": "Posologie", "4.3": "Contre-indications",
                  "4.4": "Mises en garde", "4.5": "Interactions", "4.6": "Grossesse et allaitement",
                  "4.7": "Conduite", "4.8": "Effets indésirables", "4.9": "Surdosage"}


# Libellés de fréquence (« Fréquent : », « Très rare : ») : ce ne sont pas des effets
_FREQ = {"frequent", "tres frequent", "peu frequent", "rare", "tres rare", "frequence indeterminee",
         "indeterminee", "frequence", "frequence inconnue"}


def _norm(txt: str) -> str:
    import unicodedata

    return "".join(c for c in unicodedata.normalize("NFD", txt.lower()) if unicodedata.category(c) != "Mn")


# Mentions d'EXCIPIENTS (lactose, saccharose…) : phrases réglementaires présentes dans presque tous
# les RCP (« patients présentant un déficit en lactase… »). Ce ne sont pas des effets du principe actif,
# et « lactase » ressemble trop à « lactic acidosis » pour le modèle d'embeddings (faux « connu »).
EXCIPIENT_RE = re.compile(r"lactos|lactase|galactos|saccharos|sucrase|isomaltase|fructos|excipient"
                          r"|moins de 1 mmol|essentiellement .sans sodium.", re.I)


def is_excipient(txt: str | None) -> bool:
    return bool(txt) and bool(EXCIPIENT_RE.search(_norm(txt)))


def _is_noise(txt: str) -> bool:
    core = _norm(txt).strip(" :.;,()-•")
    return len(core) < 4 or core in _FREQ or is_excipient(txt)


def split_lines(content: str, min_len: int = 4, max_len: int = 400) -> list[str]:
    """Candidats « effet » d'une rubrique, pour la comparaison fine avec un terme MedDRA.

    Trois sortes de candidats (sans doublon) :
    1. chaque LIGNE (« • Acidose lactique (voir rubrique 4.4) ») ;
    2. chaque ÉLÉMENT d'une énumération : « tachycardie, palpitations, arythmies… » donne
       « tachycardie », « palpitations »… Une ligne de 20 effets « dilue » le sens d'un effet unique ;
    3. chaque PAIRE de lignes consécutives quand l'une est courte : les PDF et les tableaux coupent
       souvent une ligne au milieu (« réactions anaphylactiq » / « ues ») ; la paire la reconstitue.
    """
    lines = [ln.strip(" •-·\t") for ln in content.splitlines()]
    lines = [ln for ln in lines if ln and not _is_noise(ln)]
    out: list[str] = []

    def add(txt: str) -> None:
        txt = re.sub(r"\s+", " ", txt).strip(" ;,.:")
        if len(txt) >= min_len and not _is_noise(txt) and txt not in out:
            out.append(txt)

    for i, line in enumerate(lines):
        if len(line) <= max_len:
            add(line)
        else:
            for sentence in re.split(r"(?<=[.;])\s+", line):
                add(sentence)
        if "," in line or ";" in line or " et " in line:
            for item in re.split(r"[,;]|\bet\b|\bou\b", line):
                add(re.sub(r"\(.*?\)", "", item))          # « (voir rubrique 4.4) » retiré
        # Une ligne terminée par « . » ou « ) » est complète : on ne la recolle pas à la suivante
        if (i + 1 < len(lines) and min(len(line), len(lines[i + 1])) < 40
                and not line.rstrip().endswith((".", ")", ":"))):
            add(f"{line} {lines[i + 1]}")
    return out


def split_passages(content: str, size: int = 800, overlap: int = 150) -> list[str]:
    """Fenêtres glissantes, coupées sur une fin de ligne quand c'est possible."""
    content = content.strip()
    if len(content) <= size:
        return [content] if content else []
    passages, start = [], 0
    while start < len(content):
        end = min(start + size, len(content))
        if end < len(content):
            cut = content.rfind("\n", start + size // 2, end)
            end = cut if cut > 0 else end
        passages.append(content[start:end].strip())
        if end >= len(content):
            break
        start = max(end - overlap, start + 1)
    return passages


def _point_id(*parts: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "|".join(parts)))


def load_reference_sections(conn: psycopg.Connection) -> list[dict]:
    return [dict(zip(["faers_name", "cis", "denomination", "source", "url", "section_code", "content"], r,
                     strict=True)) for r in conn.execute("""
        SELECT r.faers_name, r.cis, coalesce(s.denomination, r.cis), r.source, r.url,
               sec.section_code, sec.content
        FROM gold.rcp_adverse_effects r
        JOIN silver.rcp_sections sec ON sec.cis = r.cis
        LEFT JOIN bronze.bdpm_specialites s ON s.cis = r.cis
        WHERE sec.section_code = ANY(%s)
        ORDER BY r.faers_name, sec.section_code
    """, (list(PASSAGE_SECTIONS),))]


def build_index(conn: psycopg.Connection, store: VectorStore, embedder: Embedder) -> dict:
    lines, passages = [], []
    for sec in load_reference_sections(conn):
        base = {k: sec[k] for k in ("faers_name", "cis", "denomination", "source", "url", "section_code")}
        base["rubrique"] = f"{sec['section_code']} {SECTION_TITLES.get(sec['section_code'], '')}".strip()
        if sec["section_code"] in LINE_SECTIONS:
            for i, text in enumerate(split_lines(sec["content"])):
                pid = _point_id(sec["cis"], sec["section_code"], "l", str(i))
                lines.append((pid, text, {**base, "text": text}))
        for i, text in enumerate(split_passages(sec["content"])):
            # Le passage indexé rappelle la molécule et la rubrique : utile pour la recherche ET pour le LLM
            header = f"{sec['denomination']} — RCP rubrique {base['rubrique']}\n"
            passages.append((_point_id(sec["cis"], sec["section_code"], "p", str(i)), header + text,
                             {**base, "text": text}))

    for name, items in ((LINES, lines), (PASSAGES, passages)):
        if not items:
            continue
        vectors = embedder.embed([t for _, t, _ in items])
        store.recreate(name, dim=len(vectors[0]))
        points = [(pid, vec, payload) for (pid, _, payload), vec in zip(items, vectors, strict=True)]
        store.upsert(name, points)
        log.info("Collection %s : %d éléments indexés", name, len(items))
    return {"lignes": len(lines), "passages": len(passages)}


def main() -> None:
    from pharmasignal.config import load_settings
    from pharmasignal.db import connect
    from pharmasignal.ia.models import default_models

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # sinon une ligne par requête Qdrant
    embedder, _ = default_models()
    store = VectorStore.from_url(load_settings().qdrant_url)
    with connect() as conn:
        log.info("Indexation terminée : %s", build_index(conn, store, embedder))


if __name__ == "__main__":
    main()
