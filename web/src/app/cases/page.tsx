"use client";

import { useEffect, useState } from "react";
import { ApiError, formatKst, getCase, listCases } from "@/lib/api";
import type { CaseDetail, CaseSummary } from "@/types/api";

export default function CasesPage() {
  const [cases, setCases] = useState<CaseSummary[]>([]);
  const [selected, setSelected] = useState<CaseDetail | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    listCases("all")
      .then((d) => setCases(d.items))
      .catch((err) => setErrorMsg(err instanceof ApiError ? err.message : "사례 목록 조회 실패"));
  }, []);

  async function openDetail(id: string) {
    try {
      const detail = await getCase(id);
      setSelected(detail);
      setErrorMsg(null);
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "사례 상세 조회 실패");
    }
  }

  return (
    <div>
      <section className="card" aria-labelledby="cases-heading">
        <h1 id="cases-heading">검증된 사례 목록 ({cases.length}건)</h1>
        <p className="muted">
          검증된 법령·판례 근거가 연결된 사례는 B단계 검색(법령 → 판례 → 사례)에 재사용됩니다.
        </p>
        {errorMsg && (
          <div className="alert alert-danger" role="alert">
            {errorMsg}
          </div>
        )}
        {cases.length === 0 ? (
          <p className="muted">등록된 사례가 없습니다.</p>
        ) : (
          cases.map((c) => (
            <div key={c.case_id} className="card">
              <div className="row" style={{ justifyContent: "space-between" }}>
                <div>
                  <strong>{c.title}</strong>{" "}
                  <span className={`badge ${c.status === "published" ? "badge-ok" : ""}`}>
                    {c.status}
                  </span>
                  <div className="muted">
                    리비전 v{c.latest_revision_no} · 재사용 {c.reuse_count}회 · 생성(KST):{" "}
                    {formatKst(c.created_at)}
                  </div>
                  <p style={{ margin: "0.4rem 0 0 0" }}>{c.summary}</p>
                </div>
                <button type="button" className="btn" onClick={() => openDetail(c.case_id)}>
                  근거 보기
                </button>
              </div>
            </div>
          ))
        )}
      </section>

      {selected && (
        <section className="card" aria-labelledby="case-detail-heading">
          <h2 id="case-detail-heading">사례 상세: {selected.title}</h2>
          {selected.revisions.map((rev) => (
            <div key={rev.revision_no} className="card">
              <h3>리비전 v{rev.revision_no}</h3>
              <p>{rev.summary}</p>
              {rev.evidence.map((ev) => (
                <div key={ev.segment_id} className="quote-box">
                  <strong>
                    [{ev.source_type}:{ev.source_id}] {ev.document_title} ({ev.path})
                  </strong>
                  <div>{ev.text}</div>
                </div>
              ))}
            </div>
          ))}
        </section>
      )}
    </div>
  );
}
