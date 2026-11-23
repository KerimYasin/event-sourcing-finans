"""PostgreSQL bağlantı yönetimi ve şema kurulumu."""

import os
from pathlib import Path

import psycopg

SCHEMA_PATH = Path(__file__).with_name("schema.sql")


def get_database_url() -> str | None:
    """DATABASE_URL ortam değişkenini döndürür (tanımlı değilse None)."""
    return os.environ.get("DATABASE_URL") or None


def connect(database_url: str) -> psycopg.Connection:
    """Yeni bir bağlantı açar; `with` bloğu sonunda commit/rollback yapılır."""
    return psycopg.connect(database_url)


def init_schema(database_url: str) -> None:
    """schema.sql içindeki tabloları (yoksa) oluşturur."""
    with connect(database_url) as conn:
        conn.execute(SCHEMA_PATH.read_text(encoding="utf-8"))
