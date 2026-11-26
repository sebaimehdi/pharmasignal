"""Tableau de bord PharmaSignal (Streamlit) — l'écran du pharmacologue.

Il ne lit JAMAIS la base directement : il passe par l'API (séparation des couches,
une seule porte d'entrée sécurisable et supervisée).

Lancer : streamlit run dashboard/app.py   (API attendue sur API_URL, défaut http://localhost:8000)
"""
from __future__ import annotations

import json
import os

import pandas as pd
import requests
import streamlit as st

API = os.getenv("API_URL", "http://localhost:8000")
STATUTS = {"non_retrouve": "🔴 Non retrouvé (potentiellement nouveau)", "a_verifier": "🟠 À vérifier",
           "connu": "🟢 Connu (dans le RCP)", "non_qualifie": "⚪ Non qualifié"}

st.set_page_config(page_title="PharmaSignal", page_icon="💊", layout="wide")


@st.cache_data(ttl=300)
def get(path: str, **params):
    r = requests.get(f"{API}{path}", params={k: v for k, v in params.items() if v is not None}, timeout=30)
    r.raise_for_status()
    return r.json()


st.title("💊 PharmaSignal")
st.caption("Signaux de pharmacovigilance (FAERS) comparés aux notices officielles françaises (RCP)")

try:
    stats = get("/stats")
except requests.RequestException:
    st.error(f"L'API ne répond pas ({API}). Lancer : uvicorn pharmasignal.api.main:app --port 8000")
    st.stop()

onglet_vue, onglet_signaux, onglet_assistant = st.tabs(["Vue d'ensemble", "Signaux à examiner", "Assistant RCP"])

# ---------------------------------------------------------------- Vue d'ensemble
with onglet_vue:
    s = stats["par_statut"]
    c = st.columns(5)
    c[0].metric("Molécules surveillées", stats["molecules"])
    c[1].metric("Signaux détectés", stats["signaux"])
    c[2].metric("Signaux forts", stats["signaux_forts"])
    c[3].metric("Non retrouvés dans le RCP", s["non_retrouve"], help="Priorité 1 : potentiellement nouveaux")
    c[4].metric("Connus", s["connu"])
    st.caption(f"Dernière mise à jour des comptages openFDA : {stats['derniere_mise_a_jour'] or '—'}")

    mol = pd.DataFrame(get("/molecules"))
    if not mol.empty:
        st.subheader("Signaux par molécule")
        st.bar_chart(mol.set_index("dci_fr")[["n_signaux", "n_non_retrouves"]]
                     .rename(columns={"n_signaux": "Signaux", "n_non_retrouves": "Non retrouvés"}))
        st.dataframe(mol.rename(columns={"faers_name": "Molécule (FDA)", "dci_fr": "DCI", "classe": "Classe",
                                         "n_signaux": "Signaux", "n_non_retrouves": "Non retrouvés",
                                         "n_medicaments_fr": "Médicaments FR"}),
                     hide_index=True, width="stretch")

# ---------------------------------------------------------------- Signaux
with onglet_signaux:
    mol_list = get("/molecules")
    f1, f2, f3 = st.columns([2, 2, 1])
    molecule = f1.selectbox("Molécule", [None] + [m["faers_name"] for m in mol_list],
                            format_func=lambda m: "Toutes" if m is None else m)
    statut = f2.selectbox("Statut RCP", [None, *STATUTS], format_func=lambda x: "Tous" if x is None else STATUTS[x])
    fort = f3.toggle("Signaux forts seulement", value=False)
    page = get("/signals", molecule=molecule, statut=statut, fort=True if fort else None, limit=500)
    st.write(f"**{page['total']}** signaux (triés : non retrouvés d'abord, puis signaux forts, puis PRR)")
    df = pd.DataFrame(page["items"])
    if df.empty:
        st.info("Aucun signal pour ces filtres.")
    else:
        df["statut"] = df["statut_rcp"].map(STATUTS)
        vue = df[["faers_name", "reaction_pt", "n_cas", "prr", "ror_ic95_bas", "est_signal_fort", "statut",
                  "similarite"]].rename(columns={
                      "faers_name": "Molécule", "reaction_pt": "Effet (MedDRA)", "n_cas": "Cas", "prr": "PRR",
                      "ror_ic95_bas": "ROR IC95 bas", "est_signal_fort": "Fort", "statut": "Statut",
                      "similarite": "Similarité"})
        choix = st.dataframe(vue, hide_index=True, width="stretch", on_select="rerun",
                             selection_mode="single-row")
        rows = choix.selection.rows if choix and choix.selection else []
        if rows:
            r = df.iloc[rows[0]]
            st.subheader(f"{r['faers_name']} — {r['reaction_pt']}")
            a, b, c3 = st.columns(3)
            a.metric("Cas déclarés", int(r["n_cas"]))
            b.metric("PRR", r["prr"])
            c3.metric("ROR [IC 95 %]", f"{r['ror']} [{r['ror_ic95_bas']} – {r['ror_ic95_haut']}]")
            st.markdown(f"**Statut :** {r['statut']}")
            if r.get("extrait_rcp"):
                st.markdown(f"**Ligne du RCP la plus proche** (rubrique {r['rubrique_rcp']}, "
                            f"similarité {r['similarite']:.2f}) :")
                st.info(r["extrait_rcp"])
            st.caption("Un signal statistique n'est pas une preuve de causalité : il déclenche une évaluation "
                       "par un expert.")

# ---------------------------------------------------------------- Assistant
with onglet_assistant:
    st.caption("Réponses rédigées par Mistral 7B (local) uniquement à partir des RCP officiels, avec sources.")
    if "historique" not in st.session_state:
        st.session_state.historique = []
    for msg in st.session_state.historique:
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])

    question = st.chat_input("Ex. : La metformine peut-elle provoquer une acidose lactique ?")
    if question:
        st.session_state.historique.append({"role": "user", "content": question})
        with st.chat_message("user"):
            st.markdown(question)
        with st.chat_message("assistant"):
            sources: list[dict] = []

            def flux():
                with requests.post(f"{API}/ask/stream", json={"question": question}, stream=True,
                                   timeout=300) as r:
                    r.raise_for_status()
                    for line in r.iter_lines(decode_unicode=True):
                        if not line:
                            continue
                        ev = json.loads(line)
                        if ev["type"] == "sources":
                            sources.extend(ev["sources"])
                        elif ev["type"] == "texte":
                            yield ev["texte"]

            try:
                with st.spinner("Recherche dans les RCP puis rédaction (environ 1 min sur CPU)…"):
                    texte = st.write_stream(flux())
            except requests.RequestException as exc:
                texte = f"Assistant indisponible : {exc}"
                st.error(texte)
            if sources:
                with st.expander("Sources"):
                    for s in sources:
                        lien = f" — [lien]({s['url']})" if s.get("url") else ""
                        st.markdown(f"**[{s['rang']}] {s['medicament']}** — rubrique {s['rubrique']} "
                                    f"(similarité {s['similarite']}){lien}\n\n> {s['extrait']}")
        st.session_state.historique.append({"role": "assistant", "content": texte})
