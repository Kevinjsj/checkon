"""ORM 모델 (26개 테이블).

공통 규칙
- 내부 PK: bigint identity / 공개 ID: UUID(public_id)
- 시간: timestamptz, UTC 저장
- 삭제는 이번 단계에서 구현하지 않음 (FK는 ON DELETE RESTRICT 기본)
- 실행·입력·근거·인용은 복합 FK로 같은 분석·실행 소속을 강제
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Computed,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR, UUID
from sqlalchemy.orm import Mapped, mapped_column

from checkon.db import Base

JOB_STATUSES = ("queued", "running", "waiting_user", "failed", "completed")
EXTRACTION_STATUSES = ("pending", "completed", "partial", "failed")


def _in(col: str, values: tuple[str, ...]) -> str:
    return f"{col} IN (" + ", ".join(f"'{v}'" for v in values) + ")"


def pk() -> Mapped[int]:
    return mapped_column(BigInteger, Identity(always=False), primary_key=True)


def public_id() -> Mapped[uuid.UUID]:
    return mapped_column(Uuid, unique=True, nullable=False, default=uuid.uuid4,
                         server_default=text("gen_random_uuid()"))


def created_at() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


def updated_at() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), nullable=False,
                         server_default=func.now(), onupdate=func.now())


def fk(target: str, nullable: bool = False, index: bool = True) -> Mapped[Any]:
    return mapped_column(BigInteger, ForeignKey(target), nullable=nullable, index=index)


class Versioned:
    """낙관적 잠금. 동시 수정 시 StaleDataError."""

    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")


# ---------------------------------------------------------------- 작업공간
class Workspace(Base):
    __tablename__ = "workspaces"

    id: Mapped[int] = pk()
    public_id: Mapped[uuid.UUID] = public_id()
    slug: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    created_at: Mapped[datetime] = created_at()


# ---------------------------------------------------------------- 파일·법률 자료
class Artifact(Versioned, Base):
    __tablename__ = "artifacts"
    __table_args__ = (
        UniqueConstraint("workspace_id", "sha256"),
        UniqueConstraint("id", "workspace_id"),
        CheckConstraint(_in("extraction_status", EXTRACTION_STATUSES), name="extraction_status"),
        CheckConstraint("size_bytes >= 0", name="size_nonneg"),
    )
    __mapper_args__ = {"version_id_col": Versioned.version}

    id: Mapped[int] = pk()
    public_id: Mapped[uuid.UUID] = public_id()
    workspace_id: Mapped[int] = fk("workspaces.id")
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    media_type: Mapped[str] = mapped_column(String(100), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    page_count: Mapped[int | None] = mapped_column(Integer)
    storage_path: Mapped[str] = mapped_column(Text, nullable=False)
    extraction_status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending",
                                                   server_default="pending")
    extraction_error: Mapped[str | None] = mapped_column(String(64))
    extraction_message: Mapped[str | None] = mapped_column(Text)
    extracted_chars: Mapped[int | None] = mapped_column(Integer)
    extracted_text_path: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class LegalDocument(Base):
    __tablename__ = "legal_documents"
    __table_args__ = (
        UniqueConstraint("source_type", "source_id"),
        Index("ix_legal_documents_ingest_run_id", "ingest_run_id"),
    )

    id: Mapped[int] = pk()
    public_id: Mapped[uuid.UUID] = public_id()
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    source_id: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str | None] = mapped_column(Text)
    metadata_json: Mapped[dict | None] = mapped_column("metadata", JSONB)
    ingest_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = created_at()


class LegalVersion(Base):
    __tablename__ = "legal_versions"
    __table_args__ = (UniqueConstraint("document_id", "version_key"),)

    id: Mapped[int] = pk()
    document_id: Mapped[int] = fk("legal_documents.id")
    version_key: Mapped[str] = mapped_column(String(64), nullable=False)
    effective_date: Mapped[date | None] = mapped_column(Date)
    promulgated_date: Mapped[date | None] = mapped_column(Date)
    raw_path: Mapped[str | None] = mapped_column(Text)
    raw_sha256: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = created_at()


class LegalSegment(Base):
    __tablename__ = "legal_segments"
    __table_args__ = (
        UniqueConstraint("version_id", "path"),
        CheckConstraint("char_start >= 0 AND char_end > char_start", name="char_range"),
    )

    id: Mapped[int] = pk()
    version_id: Mapped[int] = fk("legal_versions.id")
    path: Mapped[str] = mapped_column(String(255), nullable=False)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    heading: Mapped[str | None] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    char_start: Mapped[int] = mapped_column(Integer, nullable=False)
    char_end: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = created_at()


class DocumentRelation(Base):
    __tablename__ = "document_relations"
    __table_args__ = (
        UniqueConstraint("from_document_id", "to_document_id", "relation_type"),
        CheckConstraint("from_document_id <> to_document_id", name="no_self"),
    )

    id: Mapped[int] = pk()
    from_document_id: Mapped[int] = fk("legal_documents.id")
    to_document_id: Mapped[int] = fk("legal_documents.id")
    relation_type: Mapped[str] = mapped_column(String(32), nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at()


# ---------------------------------------------------------------- 검색
class SearchIndex(Base):
    __tablename__ = "search_indexes"

    id: Mapped[int] = pk()
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="building",
                                        server_default="building")
    config: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = created_at()


class SearchChunk(Base):
    __tablename__ = "search_chunks"
    __table_args__ = (
        UniqueConstraint("index_id", "segment_id", "content_hash"),
        Index("ix_search_chunks_content_trgm", "content",
              postgresql_using="gin", postgresql_ops={"content": "gin_trgm_ops"}),
        Index("ix_search_chunks_tsv", "tsv", postgresql_using="gin"),
    )

    id: Mapped[int] = pk()
    index_id: Mapped[int] = fk("search_indexes.id")
    segment_id: Mapped[int] = fk("legal_segments.id")
    content: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    tsv: Mapped[Any] = mapped_column(
        TSVECTOR,
        Computed("to_tsvector('simple', content)", persisted=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = created_at()


# ---------------------------------------------------------------- 분석
class Analysis(Versioned, Base):
    __tablename__ = "analyses"
    __table_args__ = (UniqueConstraint("id", "workspace_id"),)
    __mapper_args__ = {"version_id_col": Versioned.version}

    id: Mapped[int] = pk()
    public_id: Mapped[uuid.UUID] = public_id()
    workspace_id: Mapped[int] = fk("workspaces.id")
    title: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued",
                                        server_default="queued")
    input_data: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()

    @property
    def lock_version(self) -> int:
        return self.version


class AnalysisInput(Base):
    """입력 파일과 분석은 같은 작업공간이어야 한다."""

    __tablename__ = "analysis_inputs"
    __table_args__ = (
        UniqueConstraint("analysis_id", "artifact_id"),
        ForeignKeyConstraint(["analysis_id", "workspace_id"],
                             ["analyses.id", "analyses.workspace_id"]),
        ForeignKeyConstraint(["artifact_id", "workspace_id"],
                             ["artifacts.id", "artifacts.workspace_id"]),
    )

    id: Mapped[int] = pk()
    workspace_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    analysis_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    artifact_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(32), nullable=False, default="terms",
                                      server_default="terms")
    created_at: Mapped[datetime] = created_at()


class AnalysisRun(Base):
    __tablename__ = "analysis_runs"
    __table_args__ = (
        UniqueConstraint("analysis_id", "run_no"),
        UniqueConstraint("id", "analysis_id"),
    )

    id: Mapped[int] = pk()
    public_id: Mapped[uuid.UUID] = public_id()
    analysis_id: Mapped[int] = fk("analyses.id")
    run_no: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued",
                                        server_default="queued")
    current_step: Mapped[str | None] = mapped_column(String(64))
    model_name: Mapped[str | None] = mapped_column(String(100))
    state_json: Mapped[dict | None] = mapped_column("state", JSONB)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created_at()


class Issue(Base):
    __tablename__ = "issues"
    __table_args__ = (
        ForeignKeyConstraint(["run_id", "analysis_id"],
                             ["analysis_runs.id", "analysis_runs.analysis_id"]),
        UniqueConstraint("id", "run_id"),
    )

    id: Mapped[int] = pk()
    analysis_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    run_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = created_at()


class Evidence(Base):
    __tablename__ = "evidence"
    __table_args__ = (
        UniqueConstraint("run_id", "issue_id", "segment_id"),
        UniqueConstraint("id", "run_id"),
        ForeignKeyConstraint(["issue_id", "run_id"], ["issues.id", "issues.run_id"]),
    )

    id: Mapped[int] = pk()
    run_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    issue_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    segment_id: Mapped[int] = fk("legal_segments.id")
    score: Mapped[float | None] = mapped_column()
    created_at: Mapped[datetime] = created_at()


class Finding(Base):
    __tablename__ = "findings"
    __table_args__ = (
        UniqueConstraint("id", "run_id"),
        ForeignKeyConstraint(["issue_id", "run_id"], ["issues.id", "issues.run_id"]),
    )

    id: Mapped[int] = pk()
    public_id: Mapped[uuid.UUID] = public_id()
    run_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    issue_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    risk_level: Mapped[str | None] = mapped_column(String(16))
    conclusion: Mapped[str | None] = mapped_column(Text)
    details_json: Mapped[dict | None] = mapped_column("details", JSONB)
    created_at: Mapped[datetime] = created_at()


CITATION_STATUSES = ("pending", "verified", "ambiguous", "rejected")


class Citation(Base):
    """인용은 같은 실행의 결론(finding)과 근거(evidence)만 연결한다."""

    __tablename__ = "citations"
    __table_args__ = (
        UniqueConstraint("finding_id", "evidence_id", "quote_hash"),
        ForeignKeyConstraint(["finding_id", "run_id"], ["findings.id", "findings.run_id"]),
        ForeignKeyConstraint(["evidence_id", "run_id"], ["evidence.id", "evidence.run_id"]),
        CheckConstraint(_in("verification_status", CITATION_STATUSES), name="verification_status"),
    )

    id: Mapped[int] = pk()
    run_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    finding_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    evidence_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    quote: Mapped[str | None] = mapped_column(Text)
    quote_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    quote_start: Mapped[int | None] = mapped_column(Integer)
    quote_end: Mapped[int | None] = mapped_column(Integer)
    verification_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="pending", server_default="pending"
    )
    created_at: Mapped[datetime] = created_at()


# ---------------------------------------------------------------- 실행
class Job(Versioned, Base):
    __tablename__ = "jobs"
    __table_args__ = (
        CheckConstraint(_in("status", JOB_STATUSES), name="status"),
        CheckConstraint("attempts >= 0 AND attempts <= max_attempts + 1", name="attempts"),
        Index("ix_jobs_claim", "status", "run_after", "priority", "id"),
        Index("ix_jobs_lease", "status", "lease_expires_at"),
    )
    __mapper_args__ = {"version_id_col": Versioned.version}

    id: Mapped[int] = pk()
    public_id: Mapped[uuid.UUID] = public_id()
    workspace_id: Mapped[int] = fk("workspaces.id")
    analysis_id: Mapped[int | None] = fk("analyses.id", nullable=True)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued",
                                        server_default="queued")
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=100, server_default="100")
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict,
                                          server_default=text("'{}'::jsonb"))
    result: Mapped[dict | None] = mapped_column(JSONB)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3, server_default="3")
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False,
                                                server_default=func.now())
    lease_token: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    lease_owner: Mapped[str | None] = mapped_column(String(100))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(64))
    last_error_message: Mapped[str | None] = mapped_column(Text)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class ModelCall(Base):
    __tablename__ = "model_calls"

    id: Mapped[int] = pk()
    public_id: Mapped[uuid.UUID] = public_id()
    job_id: Mapped[int | None] = fk("jobs.id", nullable=True)
    run_id: Mapped[int | None] = fk("analysis_runs.id", nullable=True)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    purpose: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    error_code: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = created_at()


class RunEvent(Base):
    __tablename__ = "run_events"

    id: Mapped[int] = pk()
    job_id: Mapped[int] = fk("jobs.id")
    run_id: Mapped[int | None] = fk("analysis_runs.id", nullable=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    data: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = created_at()


class JobCommand(Base):
    __tablename__ = "job_commands"
    __table_args__ = (
        CheckConstraint(_in("command", ("cancel", "retry", "respond")), name="command"),
    )

    id: Mapped[int] = pk()
    job_id: Mapped[int] = fk("jobs.id")
    command: Mapped[str] = mapped_column(String(16), nullable=False)
    payload: Mapped[dict | None] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending",
                                        server_default="pending")
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created_at()


# ---------------------------------------------------------------- 대화·사례
class AnalysisMessage(Base):
    __tablename__ = "analysis_messages"

    id: Mapped[int] = pk()
    public_id: Mapped[uuid.UUID] = public_id()
    analysis_id: Mapped[int] = fk("analyses.id")
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = created_at()


class AnalysisFinalization(Base):
    __tablename__ = "analysis_finalizations"
    __table_args__ = (
        UniqueConstraint("analysis_id", "run_id"),
        ForeignKeyConstraint(["run_id", "analysis_id"],
                             ["analysis_runs.id", "analysis_runs.analysis_id"]),
    )

    id: Mapped[int] = pk()
    public_id: Mapped[uuid.UUID] = public_id()
    analysis_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    run_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    snapshot_json: Mapped[dict | None] = mapped_column("snapshot", JSONB)
    finalized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created_at()


class AnalysisCase(Versioned, Base):
    __tablename__ = "analysis_cases"
    __mapper_args__ = {"version_id_col": Versioned.version}

    id: Mapped[int] = pk()
    public_id: Mapped[uuid.UUID] = public_id()
    workspace_id: Mapped[int] = fk("workspaces.id")
    source_analysis_id: Mapped[int | None] = fk("analyses.id", nullable=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft",
                                        server_default="draft")
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class CaseRevision(Base):
    __tablename__ = "case_revisions"
    __table_args__ = (UniqueConstraint("case_id", "revision_no"),)

    id: Mapped[int] = pk()
    case_id: Mapped[int] = fk("analysis_cases.id")
    revision_no: Mapped[int] = mapped_column(Integer, nullable=False)
    summary: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at()


class CaseEvidence(Base):
    __tablename__ = "case_evidence"
    __table_args__ = (UniqueConstraint("revision_id", "segment_id"),)

    id: Mapped[int] = pk()
    revision_id: Mapped[int] = fk("case_revisions.id")
    segment_id: Mapped[int] = fk("legal_segments.id")
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at()


class CaseReuse(Base):
    __tablename__ = "case_reuses"
    __table_args__ = (UniqueConstraint("case_id", "analysis_id"),)

    id: Mapped[int] = pk()
    case_id: Mapped[int] = fk("analysis_cases.id")
    analysis_id: Mapped[int] = fk("analyses.id")
    created_at: Mapped[datetime] = created_at()


# ---------------------------------------------------------------- 중복 방지
class ApiIdempotency(Base):
    __tablename__ = "api_idempotency"
    __table_args__ = (
        UniqueConstraint("workspace_id", "idempotency_key"),
        CheckConstraint(_in("status", ("processing", "completed", "failed")), name="status"),
    )

    id: Mapped[int] = pk()
    workspace_id: Mapped[int] = fk("workspaces.id", index=False)
    idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False)
    method: Mapped[str] = mapped_column(String(8), nullable=False)
    path: Mapped[str] = mapped_column(String(255), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    response_status: Mapped[int | None] = mapped_column(Integer)
    response_body: Mapped[dict | None] = mapped_column(JSONB)
    job_id: Mapped[int | None] = fk("jobs.id", nullable=True)
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


# ---------------------------------------------------------------- 조항별 계약 검토
# Note: standard_templates / standard_slots / playbook_rules / playbook_rule_legal_refs는
# document_types와 마찬가지로 Alembic으로 관리되는 정적 기준 테이블이므로 Base.metadata에 두지 않는다.
class ContractClauseReview(Base):
    __tablename__ = "contract_clause_reviews"

    id: Mapped[int] = pk()
    analysis_id: Mapped[int | None] = fk("analyses.id", nullable=True)
    session_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    document_hash: Mapped[str] = mapped_column(Text, nullable=False)
    evaluated_role: Mapped[str] = mapped_column(Text, nullable=False)
    clause_index: Mapped[int] = mapped_column(Integer, nullable=False)
    clause_title: Mapped[str] = mapped_column(Text, nullable=False)
    clause_text: Mapped[str] = mapped_column(Text, nullable=False)
    char_start: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    char_end: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    verdict: Mapped[str] = mapped_column(Text, nullable=False)
    summary_ko: Mapped[str] = mapped_column(Text, nullable=False)
    revision_hint: Mapped[str | None] = mapped_column(Text, nullable=True)
    evidence_refs: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    playbook_rule_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    finding_origin: Mapped[str | None] = mapped_column(String(32), nullable=True)
    tolerance_violation: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    contradicts_clause_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = created_at()

