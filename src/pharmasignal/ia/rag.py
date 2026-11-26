"""Assistant RAG (Retrieval-Augmented Generation) sur les RCP.

1. RECHERCHE   : la question est transformée en vecteur (BGE-M3) ; Qdrant renvoie les 3 passages
                 de RCP les plus proches, filtrés sur la molécule si elle est citée dans la question.
2. GÉNÉRATION  : Mistral 7B rédige la réponse À PARTIR DE CES PASSAGES UNIQUEMENT, en citant [1], [2]…
3. TRAÇABILITÉ : la réponse est renvoyée avec ses sources (médicament, rubrique, lien du RCP).

Seulement 3 passages : moins de texte à lire pour le modèle, donc une réponse plus rapide
(environ 25 s de lecture au lieu d'une minute sur un ordinateur sans carte graphique).

Usage : python -m pharmasignal.ia.rag "La metformine peut-elle provoquer une acidose ?"
"""
from __future__ import annotations

import sys
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass, field

from pharmasignal.ia.index_rcp import PASSAGES
from pharmasignal.ia.models import LLM, Embedder
from pharmasignal.ia.vectorstore import VectorStore

SYSTEM_PROMPT = (
    "Tu es un assistant de pharmacovigilance destiné à des pharmacologues. "
    "Réponds en français, de façon précise et concise, UNIQUEMENT à partir des extraits de RCP fournis. "
    "Cite tes sources avec leur numéro entre crochets, par exemple [1]. "
    "Si les extraits ne permettent pas de répondre, dis-le clairement : n'invente jamais. "
    "Tu aides à la décision, tu ne remplaces pas l'avis de l'expert."
)


def _fold(txt: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", txt.upper()) if unicodedata.category(c) != "Mn")


@dataclass
class Answer:
    question: str
    molecule: str | None
    sources: list[dict] = field(default_factory=list)
    text: str = ""


class RagAssistant:
    def __init__(self, store: VectorStore, embedder: Embedder, llm: LLM,
                 aliases: dict[str, str] | None = None, k: int = 3):
        """aliases : mot à reconnaître dans la question -> molécule (DCI, nom FDA, nom de marque)."""
        self.store, self.embedder, self.llm, self.k = store, embedder, llm, k
        self.aliases = {_fold(a): m for a, m in (aliases or {}).items()}

    def detect_molecule(self, question: str) -> str | None:
        words = set(_fold(question).replace("'", " ").replace("-", " ").split())
        for alias, molecule in self.aliases.items():
            if alias in words:
                return molecule
        return None

    def retrieve(self, question: str, molecule: str | None = None) -> list[dict]:
        vec = self.embedder.embed([question])[0]
        return self.store.search(PASSAGES, vec, limit=self.k, faers_name=molecule)

    @staticmethod
    def build_messages(question: str, sources: list[dict]) -> list[dict]:
        extraits = "\n\n".join(
            f"[{i}] {s.get('denomination', '')} — rubrique {s.get('rubrique', '')}\n{s.get('text', '')}"
            for i, s in enumerate(sources, 1))
        return [{"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": f"Extraits de RCP :\n\n{extraits}\n\nQuestion : {question}"}]

    def ask_stream(self, question: str) -> tuple[Answer, Iterator[str]]:
        molecule = self.detect_molecule(question)
        answer = Answer(question=question, molecule=molecule, sources=self.retrieve(question, molecule))
        if not answer.sources:
            def nothing() -> Iterator[str]:
                yield "Aucun extrait de RCP pertinent n'a été trouvé pour cette question."
            return answer, nothing()

        def gen() -> Iterator[str]:
            for token in self.llm.stream(self.build_messages(question, answer.sources)):
                answer.text += token
                yield token
        return answer, gen()

    def ask(self, question: str) -> Answer:
        answer, tokens = self.ask_stream(question)
        for _ in tokens:
            pass
        return answer


def load_aliases(conn) -> dict[str, str]:
    """DCI française, nom FDA et premier mot des noms de marque (GLUCOPHAGE, OZEMPIC…)."""
    aliases = {}
    for faers, dci in conn.execute("SELECT faers_name, dci_fr FROM ref.portfolio"):
        aliases[faers], aliases[dci] = faers, faers
    for faers, denom in conn.execute("SELECT DISTINCT faers_name, denomination FROM silver.molecule_cis"):
        first = (denom or "").split(" ")[0].strip(",")
        if len(first) >= 4 and not first[0].isdigit():
            aliases.setdefault(first, faers)
    return aliases


def build_default() -> RagAssistant:
    from pharmasignal.config import load_settings
    from pharmasignal.db import connect
    from pharmasignal.ia.models import default_models

    embedder, llm = default_models()
    with connect() as conn:
        aliases = load_aliases(conn)
    return RagAssistant(VectorStore.from_url(load_settings().qdrant_url), embedder, llm, aliases)


def main() -> None:
    question = " ".join(sys.argv[1:]) or "La metformine peut-elle provoquer une acidose lactique ?"
    assistant = build_default()
    answer, tokens = assistant.ask_stream(question)
    print(f"Molécule détectée : {answer.molecule or 'aucune'}\n")
    for token in tokens:
        print(token, end="", flush=True)
    print("\n\nSources :")
    for i, s in enumerate(answer.sources, 1):
        print(f"  [{i}] {s.get('denomination')} — rubrique {s.get('rubrique')} "
              f"(similarité {s['score']:.2f}) {s.get('url', '')}")


if __name__ == "__main__":
    main()
