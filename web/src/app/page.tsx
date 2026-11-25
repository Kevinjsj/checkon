"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import {
  ApiError,
  createAnalysis,
  fetchModels,
  uploadTermsFile,
} from "@/lib/api";
import type { ModelsStatusResponse, ProviderChoice } from "@/types/api";

export default function NewAnalysisPage() {
  const router = useRouter();
  const [inputMode, setInputMode] = useState<"paste" | "upload">("paste");
  const [title, setTitle] = useState("");
  const [termsText, setTermsText] = useState("");
  const [purposeText, setPurposeText] = useState("");
  const [userConcerns, setUserConcerns] = useState("");
  const [provider, setProvider] = useState<ProviderChoice>("qwen");
  const [file, setFile] = useState<File | null>(null);

  const [modelsInfo, setModelsInfo] = useState<ModelsStatusResponse | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // 미확정 접수는 새 키로 중복 재제출하지 않는다 (v2.0 13.2절)
  const pendingKeyRef = useRef<string | null>(null);

  useEffect(() => {
    fetchModels()
      .then(setModelsInfo)
      .catch(() => setModelsInfo(null));
  }, []);

  function getOrKeepIdempotencyKey(): string {
    if (!pendingKeyRef.current) {
      pendingKeyRef.current = crypto.randomUUID();
    }
    return pendingKeyRef.current;
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setErrorMsg(null);
    setSubmitting(true);
    const key = getOrKeepIdempotencyKey();

    try {
      if (inputMode === "upload") {
        if (!file) {
          setErrorMsg("업로드할 .txt 또는 텍스트 PDF 파일을 선택하세요.");
          setSubmitting(false);
          return;
        }
        const accepted = await uploadTermsFile(file, key);
        pendingKeyRef.current = null;
        router.push(`/analyses/${accepted.analysis_id}`);
      } else {
        if (!termsText.trim()) {
          setErrorMsg("검토할 약관 본문을 입력하세요.");
          setSubmitting(false);
          return;
        }
        const accepted = await createAnalysis(
          {
            title: title.trim() || undefined,
            terms_text: termsText,
            purpose_text: purposeText,
            user_concerns: userConcerns,
            provider,
          },
          key,
        );
        pendingKeyRef.current = null;
        router.push(`/analyses/${accepted.analysis_id}`);
      }
    } catch (err) {
      if (err instanceof ApiError) {
        setErrorMsg(`${err.message} (오류 코드: ${err.code})`);
      } else {
        setErrorMsg("요청 전송 중 일시적 네트워크 오류가 발생했습니다. 같은 키로 재시도할 수 있습니다.");
      }
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div>
      <section className="card" aria-labelledby="new-analysis-heading">
        <h1 id="new-analysis-heading">새 약관 분석 · 초안 작성</h1>
        <p className="muted">
          약관 원문 또는 텍스트 PDF와 이용 목적을 입력하면 법령·판례·검증 사례 순으로 근거를 대조합니다.
        </p>

        {modelsInfo && (
          <div className="row" style={{ marginBottom: "1rem" }} aria-live="polite">
            <span className={`badge ${modelsInfo.providers.qwen.available ? "badge-ok" : "badge-warn"}`}>
              기본 모델 Qwen ({modelsInfo.providers.qwen.configured_model}):{" "}
              {modelsInfo.providers.qwen.available ? "사용 가능" : "미기동"}
            </span>
            <span className={`badge ${modelsInfo.providers.gemini.configured ? "badge-ok" : ""}`}>
              보조 모델 Gemini (선택 시에만):{" "}
              {modelsInfo.providers.gemini.configured ? "설정됨" : "미설정"}
            </span>
          </div>
        )}

        <div className="row" role="tablist" aria-label="입력 방식 선택" style={{ marginBottom: "1rem" }}>
          <button
            type="button"
            role="tab"
            aria-selected={inputMode === "paste"}
            className={`btn ${inputMode === "paste" ? "btn-primary" : ""}`}
            onClick={() => {
              setInputMode("paste");
              pendingKeyRef.current = null;
            }}
          >
            약관 텍스트 붙여넣기
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={inputMode === "upload"}
            className={`btn ${inputMode === "upload" ? "btn-primary" : ""}`}
            onClick={() => {
              setInputMode("upload");
              pendingKeyRef.current = null;
            }}
          >
            TXT / 텍스트 PDF 업로드
          </button>
        </div>

        {errorMsg && (
          <div className="alert alert-danger" role="alert">
            {errorMsg}
          </div>
        )}

        <form onSubmit={handleSubmit}>
          {inputMode === "paste" ? (
            <>
              <div className="field">
                <label htmlFor="analysis-title">분석 제목 (선택)</label>
                <input
                  id="analysis-title"
                  type="text"
                  value={title}
                  onChange={(e) => {
                    setTitle(e.target.value);
                    pendingKeyRef.current = null;
                  }}
                  placeholder="예: 신규 서비스 이용약관 면책조항 검토"
                />
              </div>

              <div className="field">
                <label htmlFor="terms-text">약관 본문 (필수)</label>
                <textarea
                  id="terms-text"
                  rows={8}
                  value={termsText}
                  onChange={(e) => {
                    setTermsText(e.target.value);
                    pendingKeyRef.current = null;
                  }}
                  placeholder="검토할 한국어 약관 조항을 붙여넣으세요..."
                />
              </div>

              <div className="field">
                <label htmlFor="purpose-text">이용 목적 (비워두면 A단계에서 확인 질문을 생성합니다)</label>
                <input
                  id="purpose-text"
                  type="text"
                  value={purposeText}
                  onChange={(e) => {
                    setPurposeText(e.target.value);
                    pendingKeyRef.current = null;
                  }}
                  placeholder="예: 전자상거래 플랫폼 개편에 따른 약관 위법성 사전 점검"
                />
              </div>

              <div className="field">
                <label htmlFor="concerns-text">주요 우려 사항 (선택)</label>
                <input
                  id="concerns-text"
                  type="text"
                  value={userConcerns}
                  onChange={(e) => {
                    setUserConcerns(e.target.value);
                    pendingKeyRef.current = null;
                  }}
                  placeholder="예: 고의·중과실 면책, 과도한 위약금, 청약철회 제한"
                />
              </div>

              <div className="field">
                <label htmlFor="provider-select">AI 모델 선택</label>
                <select
                  id="provider-select"
                  value={provider}
                  onChange={(e) => {
                    setProvider(e.target.value as ProviderChoice);
                    pendingKeyRef.current = null;
                  }}
                >
                  <option value="qwen">Qwen2.5-14B-Instruct Q4 (기본 모델)</option>
                  <option value="gemini" disabled={modelsInfo ? !modelsInfo.providers.gemini.configured : false}>
                    Gemini (사용자 명시 선택 시에만)
                  </option>
                </select>
              </div>
            </>
          ) : (
            <div className="field">
              <label htmlFor="terms-file">파일 선택 (.txt 또는 텍스트 PDF, 최대 10MB / 200페이지)</label>
              <input
                id="terms-file"
                type="file"
                accept=".txt,.pdf,text/plain,application/pdf"
                onChange={(e) => {
                  setFile(e.target.files?.[0] || null);
                  pendingKeyRef.current = null;
                }}
              />
            </div>
          )}

          <button type="submit" className="btn btn-primary" disabled={submitting}>
            {submitting ? "접수 중..." : "비동기 분석 접수 (202)"}
          </button>
        </form>
      </section>
    </div>
  );
}
