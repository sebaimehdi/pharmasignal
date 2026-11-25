"""Diagnostic des RCP sans rubrique 4.8.

Pour chaque document en échec, affiche ce que le programme voit, et enregistre
le premier document en échec de chaque molécule dans data/diag/ pour analyse.

Usage : python scripts/diag_rcp.py
"""
from pathlib import Path

from pharmasignal.config import load_settings
from pharmasignal.db import connect
from pharmasignal.parsing.rcp import (
    extract_bdpm_rcp,
    extract_smpc,
    html_to_text,
    parse_sections,
    pdf_to_text,
)
from pharmasignal.storage.lake import MinioLake

OUT = Path("data/diag")


def main() -> None:
    s = load_settings()
    lake = MinioLake(s.minio_endpoint, s.minio_user, s.minio_password, s.minio_bucket)
    OUT.mkdir(parents=True, exist_ok=True)
    saved: set[str] = set()

    with connect() as conn:
        rows = conn.execute("""
            SELECT d.faers_name, d.cis, m.denomination, m.procedure_centralisee, d.object_key
            FROM bronze.rcp_documents d
            JOIN silver.molecule_cis m USING (faers_name, cis)
            WHERE NOT d.has_4_8
            ORDER BY d.faers_name, d.cis
        """).fetchall()

    print(f"{len(rows)} documents sans rubrique 4.8\n")
    for faers, cis, denom, central, key in rows:
        data = lake.get_bytes(key)
        if key.endswith(".pdf"):
            text, onglet = pdf_to_text(data), "PDF"
        else:
            rcp = extract_bdpm_rcp(data)
            onglet = "oui" if rcp is not None else "NON"
            text = rcp if rcp is not None else extract_smpc(html_to_text(data))
        codes = [x.code for x in parse_sections(text)]
        print(f"[{faers}] CIS {cis} {denom[:50]}")
        print(f"   centralisé={central} | onglet RCP={onglet} | taille={len(data)} | rubriques={codes[:12]}")
        print(f"   début du texte : {text[:160]!r}")
        if faers not in saved:
            ext = ".pdf" if key.endswith(".pdf") else ".html"
            path = OUT / f"{faers}_{cis}{ext}"
            path.write_bytes(data)
            saved.add(faers)
            print(f"   -> enregistré : {path}")
        print()

    # Pour les centralisés : quels PDF EMA ont été stockés ?
    print("PDF EMA stockés :", lake.list_keys("bronze/rcp/ema/"))


if __name__ == "__main__":
    main()
