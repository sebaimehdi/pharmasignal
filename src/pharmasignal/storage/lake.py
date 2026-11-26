"""Écriture dans le data lake (couche bronze).

Deux implémentations derrière la même interface :
- MinioLake : stockage objet S3 (cible en production / démo)
- LocalLake : dossier local, utilisé pour les tests et le développement hors Docker
"""
from __future__ import annotations

import gzip
import io
import json
from collections.abc import Iterable
from pathlib import Path
from typing import Protocol


class Lake(Protocol):
    def put_bytes(self, key: str, data: bytes, content_type: str = ...) -> str: ...
    def exists(self, key: str) -> bool: ...
    def list_keys(self, prefix: str) -> list[str]: ...
    def get_bytes(self, key: str) -> bytes: ...
    def etag(self, key: str) -> str: ...


def read_jsonl_gz(data: bytes) -> list[dict]:
    return [json.loads(line) for line in gzip.decompress(data).decode("utf-8").splitlines() if line]


def to_jsonl_gz(records: Iterable[dict]) -> bytes:
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb") as gz:
        for rec in records:
            gz.write((json.dumps(rec, ensure_ascii=False) + "\n").encode("utf-8"))
    return buf.getvalue()


class LocalLake:
    def __init__(self, root: str | Path):
        self.root = Path(root)

    def put_bytes(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
        path = self.root / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return key

    def exists(self, key: str) -> bool:
        return (self.root / key).exists()

    def list_keys(self, prefix: str) -> list[str]:
        base = self.root / prefix
        if not base.exists():
            return []
        return sorted(p.relative_to(self.root).as_posix() for p in base.rglob("*") if p.is_file())

    def get_bytes(self, key: str) -> bytes:
        return (self.root / key).read_bytes()

    def etag(self, key: str) -> str:
        """Empreinte du contenu (même rôle que l'ETag de MinIO / S3)."""
        import hashlib

        return hashlib.md5((self.root / key).read_bytes()).hexdigest()


class MinioLake:
    def __init__(self, endpoint: str, user: str, password: str, bucket: str, secure: bool = False):
        from minio import Minio  # import local : inutile pour les tests

        self.client = Minio(endpoint, access_key=user, secret_key=password, secure=secure)
        self.bucket = bucket
        if not self.client.bucket_exists(bucket):
            self.client.make_bucket(bucket)

    def put_bytes(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
        self.client.put_object(self.bucket, key, io.BytesIO(data), len(data), content_type=content_type)
        return key

    def exists(self, key: str) -> bool:
        from minio.error import S3Error

        try:
            self.client.stat_object(self.bucket, key)
            return True
        except S3Error:
            return False

    def list_keys(self, prefix: str) -> list[str]:
        objs = self.client.list_objects(self.bucket, prefix=prefix, recursive=True)
        return sorted(o.object_name for o in objs)

    def etag(self, key: str) -> str:
        """ETag S3 : change dès que le contenu de l'objet change (lecture des métadonnées seulement)."""
        return self.client.stat_object(self.bucket, key).etag

    def get_bytes(self, key: str) -> bytes:
        resp = self.client.get_object(self.bucket, key)
        try:
            return resp.read()
        finally:
            resp.close()
            resp.release_conn()
