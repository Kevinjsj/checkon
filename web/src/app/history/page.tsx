"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { ApiError, deleteAnalysis, formatKst, listAnalyses } from "@/lib/api";
import type { AnalysisSummary } from "@/types/api";

export default function HistoryPage() {
  const [items, setItems] = useState<AnalysisSummary[]>([]);
  const [total, setTotal] = useState(0);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  async function refresh() {
    setLoading(true);
    try {
      const data = await listAnalyses(50, 0);
      setItems(data.items);
      setTotal(data.total);
      setErrorMsg(null);
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "기록을 불러오지 못했습니다.");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    refresh();
  }, []);

  async function handleDelete(id: string) {
    if (!confirm("선택한 분석과 하위 기록을 영구 삭제하시겠습니까?")) return;
    try {
      await deleteAnalysis(id);
      await refresh();
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "삭제에 실패했습니다.");
    }
  }

  return (
    <section className="card" aria-labelledby="history-heading">
      <h1 id="history-heading">분석 기록 ({total}건)</h1>
      {errorMsg && (
        <div className="alert alert-danger" role="alert">
          {errorMsg}
        </div>
      )}
      {loading ? (
        <p className="muted">불러오는 중...</p>
      ) : items.length === 0 ? (
        <p className="muted">저장된 분석 기록이 없습니다.</p>
      ) : (
        <div>
          {items.map((item) => (
            <div key={item.analysis_id} className="card" style={{ marginBottom: "0.75rem" }}>
              <div className="row" style={{ justifyContent: "space-between" }}>
                <div>
                  <Link href={`/analyses/${item.analysis_id}`} style={{ fontWeight: 700, fontSize: "1.02rem" }}>
                    {item.title || item.analysis_id}
                  </Link>
                  <div className="muted">
                    상태: {item.status} · 모델: {item.provider} · 버전: {item.lock_version} · 생성(KST):{" "}
                    {formatKst(item.created_at)}
                  </div>
                </div>
                <div className="row">
                  <Link href={`/analyses/${item.analysis_id}`} className="btn">
                    열기
                  </Link>
                  <button
                    type="button"
                    className="btn btn-danger"
                    onClick={() => handleDelete(item.analysis_id)}
                  >
                    삭제
                  </button>
                </div>
              </div>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
