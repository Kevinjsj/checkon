"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { requestJson } from "@/lib/api";
import {
  AI_SELECTION_EVENT,
  DEFAULT_AI_SELECTION,
  FALLBACK_MODELS,
  readStoredAiSelection,
  saveAiSelection,
  type AiSelection,
  type ModelOption,
  type ModelsResponse,
} from "@/lib/ai-settings";

const links = [
  { href: "/", label: "홈", active: (path: string) => path === "/" || path === "/assistant" },
  { href: "/history", label: "분석 기록", active: (path: string) => path === "/history" || path === "/analyses" },
  { href: "/cases", label: "검증된 사례", active: (path: string) => path === "/cases" },
  { href: "/playbooks", label: "표준 기준 관리", active: (path: string) => path.startsWith("/playbooks") },
];

export function MainNavigation() {
  const pathname = usePathname();
  const [modelsConfig, setModelsConfig] = useState<ModelsResponse>(FALLBACK_MODELS);
  const [selectedAi, setSelectedAi] = useState<AiSelection>(DEFAULT_AI_SELECTION);
  const [open, setOpen] = useState(false);
  const anchorRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const stored = readStoredAiSelection();
    if (stored) setSelectedAi(stored);
    void requestJson<ModelsResponse>("/api/v1/assistant/models")
      .then((data) => {
        setModelsConfig(data);
        const restored = readStoredAiSelection(data.models);
        const next = restored || { provider: data.default_provider, model: data.default_model };
        setSelectedAi(next);
        saveAiSelection(next);
      })
      .catch(() => { /* keep fallback models */ });
  }, []);

  useEffect(() => {
    function onSelectionSync(ev: Event) {
      const detail = (ev as CustomEvent<AiSelection>).detail;
      if (detail?.provider && detail?.model) setSelectedAi(detail);
    }
    window.addEventListener(AI_SELECTION_EVENT, onSelectionSync);
    return () => window.removeEventListener(AI_SELECTION_EVENT, onSelectionSync);
  }, []);

  useEffect(() => {
    if (!open) return;
    function onDocClick(ev: MouseEvent) {
      if (anchorRef.current && !anchorRef.current.contains(ev.target as Node)) {
        setOpen(false);
      }
    }
    function onEsc(ev: KeyboardEvent) {
      if (ev.key === "Escape") setOpen(false);
    }
    document.addEventListener("mousedown", onDocClick);
    document.addEventListener("keydown", onEsc);
    return () => {
      document.removeEventListener("mousedown", onDocClick);
      document.removeEventListener("keydown", onEsc);
    };
  }, [open]);

  function chooseModel(opt: ModelOption) {
    if (!opt.available) return;
    const next: AiSelection = { provider: opt.provider, model: opt.model };
    setSelectedAi(next);
    saveAiSelection(next);
    setOpen(false);
  }

  return (
    <div className="nav-actions">
      <nav className="nav-links" aria-label="주 메뉴">
        {links.map(({ href, label, active }) => (
          <Link key={href} href={href} aria-current={active(pathname) ? "page" : undefined}>{label}</Link>
        ))}
      </nav>
      <div className="nav-settings-anchor" ref={anchorRef}>
        <button
          type="button"
          className={`nav-settings-gear-btn ${open ? "is-open" : ""}`}
          aria-haspopup="dialog"
          aria-expanded={open}
          aria-label="설정"
          title="AI 모델 설정"
          onClick={() => setOpen((prev) => !prev)}
        >
          <svg
            width="17"
            height="17"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
          >
            <circle cx="12" cy="12" r="3" />
            <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z" />
          </svg>
        </button>
        {open && (
          <div className="nav-settings-popover" role="dialog" aria-label="AI 모델 설정">
            <div className="nav-settings-head">
              <div>
                <strong>AI 분석 모델 선택</strong>
                <p>원하는 분석 엔진을 선택하면 다음 검토부터 적용됩니다.</p>
              </div>
              <button
                type="button"
                className="nav-settings-close"
                aria-label="설정 닫기"
                onClick={() => setOpen(false)}
              >
                ✕
              </button>
            </div>
            <div className="nav-settings-options" role="radiogroup" aria-label="AI 모델 목록">
              {modelsConfig.models.map((opt) => {
                const checked = selectedAi.provider === opt.provider && selectedAi.model === opt.model;
                return (
                  <button
                    key={opt.id}
                    type="button"
                    role="radio"
                    aria-checked={checked}
                    disabled={!opt.available}
                    className={`nav-model-option ${checked ? "is-selected" : ""} ${!opt.available ? "is-disabled" : ""}`}
                    onClick={() => chooseModel(opt)}
                  >
                    <div className="nav-model-option-top">
                      <span className="nav-model-radio" aria-hidden="true">{checked ? "●" : "○"}</span>
                      <strong>{opt.label}</strong>
                      <span className={`nav-model-env-badge ${opt.requires_external_api ? "is-cloud" : "is-local"}`}>
                        {opt.requires_external_api ? "클라우드 API" : "로컬 PC"}
                      </span>
                    </div>
                    <p className="nav-model-option-desc">{opt.description}</p>
                  </button>
                );
              })}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
