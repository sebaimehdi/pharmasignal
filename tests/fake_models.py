"""Faux modèles pour tester l'IA sans Ollama.

FakeEmbedder imite la propriété essentielle de BGE-M3 : deux textes qui parlent du même
CONCEPT ont des vecteurs proches, même dans deux langues différentes. Chaque concept est une
dimension ; un texte active les dimensions des concepts qu'il contient.
"""
import math
import unicodedata

CONCEPTS = [
    ("acidosis", "acidose"), ("nausea", "nausee"), ("pancreatitis", "pancreatite"),
    ("haemorrhage", "hemorragie", "saignement", "bleeding"), ("hepat", "liver", "foie"),
    ("rash", "eruption", "erytheme"), ("vitamin b12", "vitamine b12"), ("myalgia", "myalgie", "musculaire"),
    ("pregnan", "grossesse"), ("nightmare", "cauchemar", "neuropsychiatr"),
]
DIM = len(CONCEPTS) + 1


def _fold(t: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", t.lower()) if unicodedata.category(c) != "Mn")


class FakeEmbedder:
    name = "fake-bge-m3"

    def __init__(self):
        self.calls = 0

    def embed(self, texts):
        self.calls += 1
        out = []
        for text in texts:
            t = _fold(text)
            v = [1.0 if any(k in t for k in kws) else 0.0 for kws in CONCEPTS] + [0.15]  # petit bruit commun
            norm = math.sqrt(sum(x * x for x in v))
            out.append([x / norm for x in v])
        return out


class FakeLLM:
    name = "fake-mistral"

    def __init__(self, reply="Oui, l'acidose lactique est décrite [1]."):
        self.reply, self.last_messages = reply, None

    def stream(self, messages):
        self.last_messages = messages
        yield from self.reply.split(" ")
