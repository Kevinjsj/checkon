"""Versioned cache keys and PostgreSQL 3-level analysis cache."""
from __future__ import annotations

import hashlib
import json
from typing import Mapping, Sequence

from sqlalchemy import text
from sqlalchemy.orm import Session

from checkon.db import sanitize_pg_json


def encode_json(value: object) -> str:
    return json.dumps(
        sanitize_pg_json(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )


def _digest(value: object) -> str:
    return hashlib.sha256(encode_json(value).encode("utf-8")).hexdigest()


def fact_cache_key(source: str, extractor_version: str) -> str:
    return _digest({"input_sha256": hashlib.sha256(source.encode("utf-8")).hexdigest(),
                    "extractor_version": extractor_version})


def match_cache_key(facts: Sequence[Mapping], *, user_role: str | None,
                    catalog_revisions: Sequence[Mapping], engine_version: str,
                    source_policy: Sequence[Mapping]) -> str:
    # An explicit role change invalidates the match, while reusing the extracted facts.
    return _digest({"facts": sorted((_digest(dict(fact)) for fact in facts)),
                    "role": user_role, "catalog": sorted((_digest(dict(row)) for row in catalog_revisions)),
                    "engine": engine_version, "policy": sorted((_digest(dict(row)) for row in source_policy))})


def cache_get(db: Session, key: Mapping, level: int, version: str):
    row = db.execute(
        text("""SELECT result FROM analysis_cache WHERE session_id=:sid AND document_hash=:document
            AND purpose_code=:purpose AND role=:role AND cache_level=:level
            AND seed_version=:version AND expires_at > now()"""),
        {**key, "level": level, "version": version},
    ).mappings().first()
    return row["result"] if row else None


def cache_put(db: Session, key: Mapping, level: int, version: str, result) -> None:
    db.execute(
        text("""INSERT INTO analysis_cache
            (session_id,document_hash,purpose_code,role,cache_level,seed_version,result,expires_at)
            VALUES (:sid,:document,:purpose,:role,:level,:version,CAST(:result AS jsonb),now()+interval '30 days')
            ON CONFLICT (session_id,document_hash,purpose_code,role,cache_level)
            DO UPDATE SET result=EXCLUDED.result, expires_at=EXCLUDED.expires_at,
            seed_version=EXCLUDED.seed_version, version_no=analysis_cache.version_no+1"""),
        {**key, "level": level, "version": version, "result": encode_json(result)},
    )


def seed_version(db: Session) -> str:
    tables = ("document_types", "document_type_signals", "analysis_purposes", "analysis_schemas",
              "role_overlays", "legal_entities")
    signatures = [
        db.scalar(text(f"""SELECT md5(coalesce(string_agg(value, '' ORDER BY value),'')) FROM
            (SELECT md5(to_jsonb(seed)::text) AS value FROM {table} seed) versions"""))
        for table in tables
    ]
    for opt_table in ("playbook_rules", "standard_slots", "standard_templates"):
        if db.scalar(text("SELECT to_regclass(:t) IS NOT NULL"), {"t": opt_table}):
            signatures.append(
                db.scalar(text(f"""SELECT md5(coalesce(string_agg(value, '' ORDER BY value),'')) FROM
                    (SELECT md5(to_jsonb(seed)::text) AS value FROM {opt_table} seed) versions"""))
            )
    signatures.append(db.scalar(text("""SELECT md5(coalesce(string_agg(
        source_id || ':' || (metadata->>'active_version'), ',' ORDER BY source_id),'')) FROM legal_documents
        WHERE source_type='easylaw'""")))
    return hashlib.sha256(encode_json(signatures).encode()).hexdigest()
