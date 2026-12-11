"""DB 엔진·세션. 엔진은 설정을 읽어 지연 생성한다."""

from collections.abc import Iterator
from functools import lru_cache
from typing import Any

from sqlalchemy import Engine, MetaData, create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from checkon.settings import get_settings


def sanitize_pg_text(value: str) -> str:
    """Strip PostgreSQL-disallowed NUL bytes and unpaired UTF-16 surrogates."""
    if not value:
        return ""
    cleaned = value.replace("\x00", "")
    try:
        cleaned.encode("utf-8")
    except UnicodeEncodeError:
        cleaned = cleaned.encode("utf-8", errors="ignore").decode("utf-8")
    return cleaned


def sanitize_pg_json(value: Any) -> Any:
    """Recursively sanitize strings inside JSON-serializable structures for PostgreSQL json/jsonb."""
    if isinstance(value, str):
        return sanitize_pg_text(value)
    if isinstance(value, dict):
        return {
            (sanitize_pg_text(k) if isinstance(k, str) else k): sanitize_pg_json(v)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [sanitize_pg_json(item) for item in value]
    if isinstance(value, tuple):
        return [sanitize_pg_json(item) for item in value]
    return value

NAMING = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)


def database_url() -> str:
    url = get_settings().database_url.get_secret_value().strip()
    if not url:
        raise RuntimeError("APP_DATABASE_URL이 설정되지 않았습니다.")
    return url


@lru_cache
def get_engine() -> Engine:
    return create_engine(
        database_url(),
        pool_pre_ping=True,
        connect_args={"options": "-c timezone=UTC"},
    )


@lru_cache
def get_sessionmaker() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), autoflush=False, expire_on_commit=False)


def reset_engine() -> None:
    """설정 변경 후(테스트 등) 엔진을 다시 만들도록 캐시를 비운다."""
    if get_engine.cache_info().currsize:
        get_engine().dispose()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()


def get_db() -> Iterator[Session]:
    db = get_sessionmaker()()
    try:
        yield db
    finally:
        db.close()
