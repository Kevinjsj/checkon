"""Import an offline, normalized Easylaw export into the existing search index."""

import argparse
import hashlib
import json
from pathlib import Path
import re
from uuid import UUID, uuid4

from pydantic import BaseModel, Field
from sqlalchemy import bindparam, select, text
from sqlalchemy.dialects.postgresql import JSONB

from checkon.db import get_sessionmaker
from checkon.models import LegalDocument, LegalSegment, LegalVersion, SearchChunk, SearchIndex


class Section(BaseModel):
    heading: str = Field(min_length=1, max_length=250)
    content: str = Field(min_length=1, max_length=500_000)


class Entry(BaseModel):
    source_id: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=500)
    # Existing clients keep the historic aliases; newly collected categories use
    # the official top-level category code returned by Easylaw.
    domain: str = Field(pattern=r"^(lease|employment|loan|[0-9]{1,13})$")
    domain_label: str = Field(default="", max_length=200)
    collection_method: str = Field(default="api", pattern=r"^(api|pdf)$")
    sections: list[Section] = Field(min_length=1, max_length=300)
    source_url: str | None = Field(default=None, max_length=500,
                                   pattern=r"^https://(?:www\.)?easylaw\.go\.kr/")


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def section_chunks(content: str, target: int = 2000):
    paragraphs = re.split(r"\n\s*\n", content.strip())
    chunk = ""
    for paragraph in paragraphs:
        if chunk and len(chunk) + len(paragraph) + 2 > target:
            yield chunk
            chunk = ""
        chunk = f"{chunk}\n\n{paragraph}" if chunk else paragraph
    if chunk:
        yield chunk


def record_change(db, run_id, document, *, was_new=False):
    db.execute(text("""INSERT INTO easylaw_ingest_changes (run_id,document_id,was_new,before_title,before_metadata)
        VALUES (:run,:doc,:new,:title,:metadata)""").bindparams(bindparam("metadata", type_=JSONB)),
        {"run": run_id, "doc": document.id, "new": was_new, "title": document.title,
         "metadata": document.metadata_json})


def import_export(path: Path, *, complete_domains: frozenset[str] = frozenset()) -> tuple[str, int]:
    if path.stat().st_size > 128 * 1024 * 1024:
        raise ValueError("Export exceeds 128 MiB.")
    entries = [Entry.model_validate(item) for item in json.loads(path.read_text(encoding="utf-8-sig"))]
    if not entries or len({entry.source_id for entry in entries}) != len(entries):
        raise ValueError("Export must contain entries with unique source IDs.")
    if not complete_domains <= {entry.domain for entry in entries}:
        raise ValueError("Every complete domain must contain at least one collected entry.")
    run_id = uuid4()
    count = 0
    with get_sessionmaker().begin() as db:
        db.execute(text("SELECT pg_advisory_xact_lock(20261127, 7)"))
        index = db.scalar(select(SearchIndex).where(SearchIndex.name == "easylaw"))
        if index is None:
            index = SearchIndex(name="easylaw", kind="fts", status="active")
            db.add(index)
            db.flush()
        for entry in entries:
            document = db.scalar(select(LegalDocument).where(
                LegalDocument.source_type == "easylaw", LegalDocument.source_id == entry.source_id,
            ))
            was_new = document is None
            if was_new:
                document = LegalDocument(source_type="easylaw", source_id=entry.source_id,
                                         title=entry.title, ingest_run_id=run_id)
                db.add(document)
                db.flush()
            version_key = digest(entry.model_dump_json(exclude={"domain_label", "collection_method"}))
            version = db.scalar(select(LegalVersion).where(
                LegalVersion.document_id == document.id, LegalVersion.version_key == version_key,
            ))
            if version is not None and (document.metadata_json or {}).get("active_version") == version.id:
                current_metadata = dict(document.metadata_json or {})
                metadata_changed = (
                    document.title != entry.title
                    or current_metadata.get("domain") != entry.domain
                    or current_metadata.get("domain_label") != (entry.domain_label or entry.domain)
                    or current_metadata.get("source_url") != entry.source_url
                    or current_metadata.get("collection_method") != entry.collection_method
                )
                if metadata_changed:
                    record_change(db, run_id, document, was_new=was_new)
                    document.title = entry.title
                    document.metadata_json = {
                        **current_metadata, "domain": entry.domain,
                        "domain_label": entry.domain_label or entry.domain,
                        "active_version": version.id, "last_run_id": str(run_id),
                        "source_url": entry.source_url,
                        "collection_method": entry.collection_method,
                    }
                    count += 1
                continue
            record_change(db, run_id, document, was_new=was_new)
            if version is None:
                version = LegalVersion(document_id=document.id, version_key=version_key, raw_sha256=version_key)
                db.add(version)
                db.flush()
                offset = 0
                chunks = [(section.heading, chunk) for section in entry.sections
                          for chunk in section_chunks(section.content)]
                if not chunks:
                    raise ValueError("An entry has no non-empty sections.")
                indexed_attributions = set()
                for ordinal, (heading, content) in enumerate(chunks, 1):
                    segment = LegalSegment(version_id=version.id, path=f"section/{ordinal}",
                                           ordinal=ordinal, heading=heading, text=content,
                                           char_start=offset, char_end=offset + len(content))
                    db.add(segment)
                    db.flush()
                    attribution = entry.collection_method == "pdf" and content.lstrip().startswith("<출처:")
                    if not attribution or content not in indexed_attributions:
                        db.add(SearchChunk(index_id=index.id, segment_id=segment.id,
                                           content=content, content_hash=digest(content)))
                    if attribution:
                        indexed_attributions.add(content)
                    offset += len(content) + 1
            document.title = entry.title
            document.metadata_json = {"domain": entry.domain,
                                      "collection_method": entry.collection_method,
                                      "domain_label": entry.domain_label or entry.domain,
                                      "active_version": version.id,
                                      "last_run_id": str(run_id), "source_url": entry.source_url}
            count += 1
        if complete_domains:
            active = db.scalars(select(LegalDocument).where(
                LegalDocument.source_type == "easylaw",
                LegalDocument.metadata_json["collection_method"].as_string().is_distinct_from("pdf"),
                LegalDocument.metadata_json["domain"].as_string().in_(complete_domains),
                LegalDocument.metadata_json["active_version"].as_integer().is_not(None),
                LegalDocument.source_id.not_in([entry.source_id for entry in entries]),
            )).all()
            for document in active:
                record_change(db, run_id, document)
                document.metadata_json = {**document.metadata_json, "active_version": None, "last_run_id": str(run_id)}
                count += 1
    return str(run_id), count


def rollback_run(run_id: UUID) -> int:
    with get_sessionmaker().begin() as db:
        db.execute(text("SELECT pg_advisory_xact_lock(20261127, 7)"))
        changes = db.execute(text("SELECT * FROM easylaw_ingest_changes WHERE run_id=:run"),
                             {"run": run_id}).mappings().all()
        for change in changes:
            document = db.get(LegalDocument, change["document_id"])
            if (document.metadata_json or {}).get("last_run_id") != str(run_id):
                raise ValueError("A newer run already changed this document; roll it back first.")
            if change["was_new"]:
                document.metadata_json = {**document.metadata_json, "active_version": None, "last_run_id": None}
            else:
                document.title = change["before_title"]
                document.metadata_json = change["before_metadata"]
        db.execute(text("DELETE FROM easylaw_ingest_changes WHERE run_id=:run"), {"run": run_id})
        return len(changes)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", type=Path, nargs="?")
    parser.add_argument("--complete-domain", action="append", choices=["lease", "employment", "loan"], default=[])
    parser.add_argument("--rollback-run", type=UUID)
    request = parser.parse_args()
    if request.rollback_run:
        if request.export or request.complete_domain:
            parser.error("Rollback cannot be combined with an import.")
        print(f"changed_documents={rollback_run(request.rollback_run)}")
        return
    if request.export is None:
        parser.error("Provide an export path or --rollback-run.")
    run, count = import_export(request.export, complete_domains=frozenset(request.complete_domain))
    print(f"ingest_run_id={run} changed_documents={count}")


if __name__ == "__main__":
    main()

