"use client";

import { useState } from "react";
import { requestJson } from "@/lib/api";
import type { BasisRef, FactChip, IssueCard } from "@/lib/issue-card";

type Labels = Record<string, string>;

function FactChips({ facts, labels }: { facts: FactChip[]; labels: Labels }) {
  const [all, setAll] = useState(false);
  const visible = all ? facts : facts.slice(0, 8);
  return <div className="issue-facts">
    {visible.map((fact) => <div key={fact.fact_id} className="issue-fact">
      {[fact.role?.label, labels[fact.action.code] || fact.action.label, fact.object.text,
        labels[fact.polarity.code] || fact.polarity.label,
        labels[fact.attribution.code] || fact.attribution.label].filter(Boolean).map((part, index) =>
        <span key={index}>{part}</span>)}
    </div>)}
    {facts.length > 8 && <button type="button" onClick={() => setAll(!all)}>
      {all ? (labels.show_less || "접기") : (labels.show_more || "더 보기")}
    </button>}
  </div>;
}

/** W11 2단계 근거 펼치기: 1단계 요약 제목 -> 2단계 원문 인용·출처 고지 */
function BasisList({ basis, labels }: { basis: BasisRef[]; labels: Labels }) {
  return <details className="issue-bases-expand">
    <summary>{labels.basis_toggle_open || "법령·판례 근거 자세히 보기"} ({basis.length}건)</summary>
    <section className="issue-bases" aria-label={labels.basis || "근거"}>
      {basis.map((item) => <figure key={item.ref_id}>
        <figcaption>{item.kind === "law" ? `${item.law_name} 제${item.article.no}조` :
          item.kind === "prec" ? `${item.court_name} ${item.case_number}` : item.title}
          {item.kind === "prec" && <small>{item.decision_date || labels.date_missing || "선고일 정보 없음"}</small>}
        </figcaption>
        <details className="issue-quote-step">
          <summary>원문 인용 확인</summary>
          <blockquote>{item.quote.text}</blockquote>
          {item.kind === "prec" && <small>{labels.precedent_time_notice || "선고 당시 판단"}</small>}
          {item.kind === "easylaw" && <small>{item.attribution}</small>}
        </details>
      </figure>)}
    </section>
  </details>;
}

function CardFeedback({ matchId }: { matchId: string }) {
  const [sent, setSent] = useState<string | null>(null);
  const numericId = Number(matchId);
  if (!Number.isInteger(numericId) || numericId <= 0) return null;
  const submit = async (kind: "helpful" | "not_relevant" | "incorrect") => {
    try {
      await requestJson("/api/v1/assistant/feedback", {
        method: "POST",
        body: JSON.stringify({ match_id: numericId, kind }),
      });
      setSent(kind);
    } catch {
      /* non-blocking feedback */
    }
  };
  return <div className="issue-feedback">
    {sent ? <small>의견을 기록했습니다.</small> : <>
      <button type="button" onClick={() => void submit("helpful")}>도움됨</button>
      <button type="button" onClick={() => void submit("not_relevant")}>관련 없음</button>
      <button type="button" onClick={() => void submit("incorrect")}>부정확</button>
    </>}
  </div>;
}

export function IssueCards({
  cards,
  labels,
  readOnly = false,
}: {
  cards: IssueCard[];
  labels: Labels;
  readOnly?: boolean;
}) {
  const core = cards.filter((card) => card.display.section === "core");
  const folded = cards.filter((card) => card.display.section === "folded");
  const render = (card: IssueCard) => <article className="issue-card" key={card.card_id}>
    <header><span className="issue-grade" aria-label={`${labels.grade || "등급"} ${card.grade}`}>
      {labels.grade || "등급"} {card.grade}</span><h3>{card.issue.title}</h3></header>
    <p>{card.description.text}</p>
    {card.perspective.mode === "both" && <p>{labels.perspective_both || "양쪽 관점"}</p>}
    <FactChips facts={card.facts} labels={labels} />
    {card.actions.length > 0 && <section><h4>확인 절차 안내</h4><ol>
      {card.actions.map((step) => <li key={step.seq}>{step.text}
        {step.authority && <small> ({step.authority})</small>}</li>)}
    </ol></section>}
    {card.missing.length > 0 && <section><h4>{labels.missing || "확인이 필요한 사항"}</h4><ul>
      {card.missing.map((item) => <li key={item.slot_id}>{item.question}</li>)}
    </ul></section>}
    {card.deadline && <section><h4>{labels.deadline || "기한·절차"}</h4>
      {card.deadline.period_text && <blockquote>{card.deadline.period_text}</blockquote>}
      {card.deadline.start_date && <p>{labels.input_date || "입력된 날짜"}: {card.deadline.start_date}</p>}
      <p>{labels.deadline_not_computed || "기한은 인용된 규정에서 확인해 주세요."}</p>
    </section>}
    <BasisList basis={card.basis} labels={labels} />
    {card.limits.length > 0 && <ul>{card.limits.map((limit) =>
      <li key={`${limit.code}-${limit.ref_id}`}>{limit.text}</li>)}</ul>}
    {!readOnly && card.feedback?.enabled && card.match_id && <CardFeedback matchId={card.match_id} />}
  </article>;
  return <div className="issue-cards">
    {core.length > 0 && <section aria-label={labels.core || "핵심 쟁점"}>
      <h2>{labels.core || "핵심 쟁점"}</h2>{core.map(render)}
    </section>}
    {folded.length > 0 && <details><summary>{labels.folded || "관련 규정 안내"}</summary>{folded.map(render)}</details>}
  </div>;
}
