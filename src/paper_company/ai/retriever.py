"""법령·판례·검증된 사례 순서 검색기 (PostgreSQL FTS simple + pg_trgm).

원칙 (v2.0 10.2절):
- 검색은 반드시 법령(law) → 판례(prec) → 검증된 사례(case) 순서로 수행한다.
- 검색 품질 측정 전 외부 벡터 DB를 사용하지 않는다.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from paper_company.models import (
    AnalysisCase,
    CaseEvidence,
    CaseRevision,
    LegalDocument,
    LegalSegment,
    LegalVersion,
    SearchChunk,
)


@dataclass(frozen=True)
class SearchHit:
    segment_id: int
    document_id: int
    source_type: str  # "law" | "prec" | "case"
    source_id: str
    title: str
    path: str
    heading: str | None
    text: str
    score: float
    tier: int  # 1=law, 2=prec, 3=case
    match_kind: str  # "fts" | "trgm" | "case"


class LegalRetriever:
    """PostgreSQL FTS simple + pg_trgm 기반 법률 검색기."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def search_ordered(
        self,
        queries: Iterable[str],
        *,
        limit_per_tier: int = 5,
    ) -> list[SearchHit]:
        """법령 → 판례 → 검증된 사례 순서로 중복 없이 근거 구간을 검색한다."""
        clean_queries = [q.strip() for q in queries if q and q.strip()]
        if not clean_queries:
            return []

        hits: list[SearchHit] = []
        seen_segments: set[int] = set()

        # 1. 법령 (law)
        for hit in self._search_source_type("law", clean_queries, limit=limit_per_tier, tier=1):
            if hit.segment_id not in seen_segments:
                seen_segments.add(hit.segment_id)
                hits.append(hit)

        # 2. 판례 (prec)
        for hit in self._search_source_type("prec", clean_queries, limit=limit_per_tier, tier=2):
            if hit.segment_id not in seen_segments:
                seen_segments.add(hit.segment_id)
                hits.append(hit)

        # 3. 검증된 사례 (published analysis_cases -> case_evidence -> legal_segments)
        for hit in self._search_cases(clean_queries, limit=limit_per_tier):
            if hit.segment_id not in seen_segments:
                seen_segments.add(hit.segment_id)
                hits.append(hit)

        return hits

    def _search_source_type(
        self,
        source_type: str,
        queries: list[str],
        *,
        limit: int,
        tier: int,
    ) -> list[SearchHit]:
        results: list[SearchHit] = []
        seen: set[int] = set()

        for query in queries:
            if len(results) >= limit:
                break
            remaining = limit - len(results)

            # 1차: FTS simple (tsv 컬럼 활용)
            fts_stmt = (
                select(
                    LegalSegment.id,
                    LegalDocument.id.label("doc_id"),
                    LegalDocument.source_type,
                    LegalDocument.source_id,
                    LegalDocument.title,
                    LegalSegment.path,
                    LegalSegment.heading,
                    LegalSegment.text,
                    func.ts_rank_cd(SearchChunk.tsv, func.plainto_tsquery("simple", query)).label("rank"),
                )
                .join(SearchChunk, SearchChunk.segment_id == LegalSegment.id)
                .join(LegalVersion, LegalSegment.version_id == LegalVersion.id)
                .join(LegalDocument, LegalVersion.document_id == LegalDocument.id)
                .where(
                    LegalDocument.source_type == source_type,
                    SearchChunk.tsv.op("@@")(func.plainto_tsquery("simple", query)),
                )
                .order_by(func.ts_rank_cd(SearchChunk.tsv, func.plainto_tsquery("simple", query)).desc())
                .limit(remaining)
            )
            for row in self.session.execute(fts_stmt).all():
                if row.id in seen:
                    continue
                seen.add(row.id)
                results.append(
                    SearchHit(
                        segment_id=row.id,
                        document_id=row.doc_id,
                        source_type=row.source_type,
                        source_id=row.source_id,
                        title=row.title or row.source_id,
                        path=row.path,
                        heading=row.heading,
                        text=row.text,
                        score=float(row.rank or 0.5),
                        tier=tier,
                        match_kind="fts",
                    )
                )

            if len(results) >= limit:
                break

            # 2차: Trigram 부분 일치 보조 (복합 명사/조사 결합 대응)
            tokens = [tok for tok in query.split() if len(tok) >= 2]
            if not tokens:
                tokens = [query]
            ilike_clauses = [SearchChunk.content.ilike(f"%{tok}%") for tok in tokens[:3]]
            remaining = limit - len(results)
            trgm_stmt = (
                select(
                    LegalSegment.id,
                    LegalDocument.id.label("doc_id"),
                    LegalDocument.source_type,
                    LegalDocument.source_id,
                    LegalDocument.title,
                    LegalSegment.path,
                    LegalSegment.heading,
                    LegalSegment.text,
                )
                .join(SearchChunk, SearchChunk.segment_id == LegalSegment.id)
                .join(LegalVersion, LegalSegment.version_id == LegalVersion.id)
                .join(LegalDocument, LegalVersion.document_id == LegalDocument.id)
                .where(
                    LegalDocument.source_type == source_type,
                    or_(*ilike_clauses),
                )
                .limit(remaining)
            )
            for row in self.session.execute(trgm_stmt).all():
                if row.id in seen:
                    continue
                seen.add(row.id)
                results.append(
                    SearchHit(
                        segment_id=row.id,
                        document_id=row.doc_id,
                        source_type=row.source_type,
                        source_id=row.source_id,
                        title=row.title or row.source_id,
                        path=row.path,
                        heading=row.heading,
                        text=row.text,
                        score=0.4,
                        tier=tier,
                        match_kind="trgm",
                    )
                )

        return results[:limit]

    def _search_cases(self, queries: list[str], *, limit: int) -> list[SearchHit]:
        """검증(published)된 기존 사례의 근거 조문·판례를 검색한다."""
        results: list[SearchHit] = []
        seen: set[int] = set()

        for query in queries:
            if len(results) >= limit:
                break
            tokens = [tok for tok in query.split() if len(tok) >= 2] or [query]
            conds = [
                or_(
                    AnalysisCase.title.ilike(f"%{tok}%"),
                    CaseRevision.summary.ilike(f"%{tok}%"),
                    LegalSegment.text.ilike(f"%{tok}%"),
                )
                for tok in tokens[:3]
            ]
            stmt = (
                select(
                    LegalSegment.id,
                    LegalDocument.id.label("doc_id"),
                    LegalDocument.source_id,
                    AnalysisCase.title.label("case_title"),
                    LegalSegment.path,
                    LegalSegment.heading,
                    LegalSegment.text,
                )
                .join(CaseEvidence, CaseEvidence.segment_id == LegalSegment.id)
                .join(CaseRevision, CaseEvidence.revision_id == CaseRevision.id)
                .join(AnalysisCase, CaseRevision.case_id == AnalysisCase.id)
                .join(LegalVersion, LegalSegment.version_id == LegalVersion.id)
                .join(LegalDocument, LegalVersion.document_id == LegalDocument.id)
                .where(
                    AnalysisCase.status == "published",
                    or_(*conds),
                )
                .limit(limit - len(results))
            )
            for row in self.session.execute(stmt).all():
                if row.id in seen:
                    continue
                seen.add(row.id)
                results.append(
                    SearchHit(
                        segment_id=row.id,
                        document_id=row.doc_id,
                        source_type="case",
                        source_id=row.source_id,
                        title=row.case_title,
                        path=row.path,
                        heading=row.heading,
                        text=row.text,
                        score=0.6,
                        tier=3,
                        match_kind="case",
                    )
                )

        return results[:limit]
