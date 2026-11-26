"""Petite couche au-dessus de Qdrant (base vectorielle NoSQL).

Isoler Qdrant ici permet de tester avec une base Qdrant en mémoire (`QdrantClient(":memory:")`),
et de changer de base vectorielle sans toucher au reste du code.
"""
from __future__ import annotations

from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    MatchAny,
    MatchValue,
    PointStruct,
    VectorParams,
)


class VectorStore:
    def __init__(self, client: QdrantClient):
        self.client = client

    @classmethod
    def from_url(cls, url: str) -> VectorStore:
        return cls(QdrantClient(url=url, timeout=60))

    @classmethod
    def in_memory(cls) -> VectorStore:
        return cls(QdrantClient(":memory:"))

    def recreate(self, name: str, dim: int) -> None:
        if self.client.collection_exists(name):
            self.client.delete_collection(name)
        # Distance cosinus : mesure la proximité de sens, indépendamment de la longueur des textes
        self.client.create_collection(name, vectors_config=VectorParams(size=dim, distance=Distance.COSINE))

    def upsert(self, name: str, points: list[tuple[str, list[float], dict]], batch: int = 256) -> None:
        for i in range(0, len(points), batch):
            self.client.upsert(name, [PointStruct(id=pid, vector=vec, payload=pl)
                                      for pid, vec, pl in points[i:i + batch]])

    def search(self, name: str, vector: list[float], limit: int = 3, **filters) -> list[dict]:
        """Recherche des plus proches voisins, filtrée sur les métadonnées (molécule, rubrique…)."""
        must = []
        for key, value in filters.items():
            if value is None:
                continue
            many = isinstance(value, (list, tuple, set))
            cond = MatchAny(any=list(value)) if many else MatchValue(value=value)
            must.append(FieldCondition(key=key, match=cond))
        hits = self.client.query_points(name, query=vector, limit=limit,
                                        query_filter=Filter(must=must) if must else None).points
        return [{"score": h.score, **(h.payload or {})} for h in hits]
