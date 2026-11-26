"""Accès aux modèles open source servis par Ollama (en local : aucune donnée ne sort).

- Embeddings : BGE-M3 (licence MIT, multilingue) -> vecteurs de 1024 dimensions.
  Deux textes de même sens ont des vecteurs proches, même dans deux langues différentes :
  « lactic acidosis » (FAERS, anglais) ~ « acidose lactique » (RCP, français).
- Génération : Mistral 7B (licence Apache 2.0, Mistral AI).
"""
from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Protocol

import requests


class Embedder(Protocol):
    name: str

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class LLM(Protocol):
    name: str

    def stream(self, messages: list[dict]) -> Iterator[str]: ...


class OllamaEmbedder:
    def __init__(self, url: str, model: str = "bge-m3", batch_size: int = 32, timeout: int = 300):
        self.url, self.name, self.batch_size, self.timeout = url.rstrip("/"), model, batch_size, timeout

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for i in range(0, len(texts), self.batch_size):
            resp = requests.post(f"{self.url}/api/embed",
                                 json={"model": self.name, "input": texts[i:i + self.batch_size],
                                       "keep_alive": "30m"},
                                 timeout=self.timeout)
            resp.raise_for_status()
            vectors.extend(resp.json()["embeddings"])
        return vectors


class OllamaLLM:
    def __init__(self, url: str, model: str = "mistral", temperature: float = 0.1, timeout: int = 600):
        self.url, self.name, self.temperature, self.timeout = url.rstrip("/"), model, temperature, timeout

    def stream(self, messages: list[dict]) -> Iterator[str]:
        """Renvoie la réponse morceau par morceau (affichage progressif, comme un chat)."""
        with requests.post(f"{self.url}/api/chat",
                           json={"model": self.name, "messages": messages, "stream": True,
                                 # temperature basse : réponses factuelles, peu d'invention
                                 "options": {"temperature": self.temperature, "num_ctx": 4096},
                                 "keep_alive": "30m"},  # garde le modèle chargé (évite 17 s de chargement)
                           stream=True, timeout=self.timeout) as resp:
            resp.raise_for_status()
            for line in resp.iter_lines():
                if not line:
                    continue
                chunk = json.loads(line)
                if chunk.get("message", {}).get("content"):
                    yield chunk["message"]["content"]
                if chunk.get("done"):
                    break


def default_models():
    from pharmasignal.config import load_settings

    s = load_settings()
    return OllamaEmbedder(s.ollama_url, s.embedding_model), OllamaLLM(s.ollama_url, s.llm_model)
