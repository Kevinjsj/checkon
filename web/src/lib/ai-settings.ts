export type AiSelection = {
  provider: "qwen" | "gemini";
  model: string;
};

export type ModelOption = {
  id: string;
  provider: "qwen" | "gemini";
  model: string;
  label: string;
  description: string;
  available: boolean;
  requires_external_api: boolean;
  deprecated?: boolean;
};

export type ModelsResponse = {
  default_provider: "qwen" | "gemini";
  default_model: string;
  models: ModelOption[];
};

export const AI_SELECTION_STORAGE_KEY = "checkon.ai_selection";
export const AI_SELECTION_EVENT = "checkon-ai-selection";

export const DEFAULT_AI_SELECTION: AiSelection = {
  provider: "qwen",
  model: "qwen2.5:14b",
};

export const FALLBACK_MODELS: ModelsResponse = {
  default_provider: "qwen",
  default_model: "qwen2.5:14b",
  models: [
    {
      id: "qwen:qwen2.5:14b",
      provider: "qwen",
      model: "qwen2.5:14b",
      label: "로컬 Qwen (qwen2.5:14b)",
      description: "PC 로컬 실행 · 계약서 원문 외부 미전송 (기본 모델)",
      available: true,
      requires_external_api: false,
    },
  ],
};

export function readStoredAiSelection(models?: ModelOption[]): AiSelection | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.localStorage.getItem(AI_SELECTION_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<AiSelection>;
    if (parsed.provider !== "qwen" && parsed.provider !== "gemini") return null;
    if (!parsed.model) return null;
    if (models) {
      const matched = models.find(
        (m) => m.available && m.provider === parsed.provider && m.model === parsed.model,
      );
      return matched ? { provider: matched.provider, model: matched.model } : null;
    }
    return { provider: parsed.provider, model: parsed.model };
  } catch {
    return null;
  }
}

export function saveAiSelection(selection: AiSelection): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(AI_SELECTION_STORAGE_KEY, JSON.stringify(selection));
  } catch { /* ignore storage errors */ }
  window.dispatchEvent(new CustomEvent<AiSelection>(AI_SELECTION_EVENT, { detail: selection }));
}
