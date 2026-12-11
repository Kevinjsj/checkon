"""Local-only Qwen fact extraction with code-validated selections."""
from dataclasses import dataclass
from collections import defaultdict
from datetime import date, datetime
import hashlib
import json
import re
from zoneinfo import ZoneInfo

import httpx

from checkon.settings import get_settings
from .facts import DOMAINS, prepare, validated_selection

MODEL = "qwen2.5:14b"
VERSION = "w4-qwen-v2"
STOP_STEMS = frozenset({
    "저", "제", "우리", "그것", "이것", "저것", "경우", "상황", "사실", "문제", "내용",
    "부분", "정도", "때문", "이상", "이하", "최근", "지난", "오늘", "어제", "작년",
    "올해", "나중", "아직", "다시", "함께", "모두", "다른", "누구", "무엇", "여기", "거기",
    "그후", "다음", "이번", "각", "위", "아래",
})
GENERIC_ACTIONS = frozenset({"state", "term", "perform"})
CUES = {
    "real_estate": ("임대인", "임차인", "임대차", "전세", "월세", "보증금"),
    "labor": ("근로계약", "임금", "퇴직금", "해고"),
    "consumer": ("환불", "청약철회", "배송"),
    "finance": ("차용증", "대출", "채무"),
    "tax": ("세액", "과세", "세금", "납세"),
    "admin": ("행정처분", "행정심판", "불복"),
}
PARTICLE_SUFFIXES = ("에게서", "으로", "에서", "에게", "까지", "부터", "처럼", "보다",
                     "으로", "이라", "라고", "을", "를", "이", "가", "은", "는", "의",
                     "에", "도", "만", "와", "과")


def source_object_candidates(masked_source: str) -> set[str]:
    """Extract located object candidates from the input, without reference labels.

    These are only candidates for the model to select; validation still requires
    an exact source span and keeps the resulting fact inferred.
    """
    candidates = set()
    for token in re.findall(r"[가-힣]{2,20}", masked_source):
        for suffix in PARTICLE_SUFFIXES:
            if token.endswith(suffix) and len(token) > len(suffix):
                stem = token[:-len(suffix)]
                if 1 <= len(stem) <= 16 and stem not in STOP_STEMS:
                    candidates.add(stem)
                break
    return candidates


@dataclass(frozen=True)
class FactGraph:
    facts: tuple[dict, ...]
    domains: tuple[str, ...]
    notes: tuple[str, ...]
    extractor_version: str = VERSION


async def extract_facts(source: str, *, action_descriptions: dict[str,str], allowed_objects: set[str],
                        window_sentences: int, consistency: bool, quality: str = "native",
                        document: bool = False, document_term_limit: int = 0,
                        reference_date: date | None = None) -> FactGraph:
    if window_sentences < 1 or document_term_limit < 0:
        raise ValueError("Invalid extraction limit")
    prepared=prepare(source)
    reference_date=reference_date or datetime.now(ZoneInfo("Asia/Seoul")).date()
    output=[]
    domains={domain for domain,cues in CUES.items() if any(cue in prepared.text for cue in cues)}
    notes=set()
    actions=set(action_descriptions)
    lexical_terms={re.sub(r"\s+", "", term) for term in allowed_objects if term and len(term)<=100}
    source_terms=source_object_candidates(prepared.text)
    terms=lexical_terms | source_terms
    matcher = re.compile("|".join(re.escape(term) for term in sorted(terms, key=lambda term: (-len(term), term))
                                  if term)) if any(terms) else None
    object_spans = {}
    for i, sentence in enumerate(prepared.sentences):
        raw = prepared.text[sentence.start:sentence.end]
        positions = [j for j,ch in enumerate(raw) if not ch.isspace()]
        compact = "".join(raw[j] for j in positions)
        object_spans[i] = [
            {"id": index, "start": sentence.start+positions[match.start()],
             "end": sentence.start+positions[match.end()-1]+1, "text": match[0]}
            for index, match in enumerate(matcher.finditer(compact))
        ] if matcher else []
    settings = get_settings()
    model_name = settings.qwen_model.strip() or MODEL
    base_url = settings.qwen_base_url.rstrip("/")
    valid_actions = sorted(actions - {"other"}) or ["state"]
    response_schema = {
        "type": "object",
        "properties": {
            "domains": {"type": "array", "items": {"type": "string", "enum": sorted(DOMAINS)}},
            "facts": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "sentence_id": {"type": "integer"},
                        "action_type": {"type": "string", "enum": valid_actions},
                        "object_id": {"type": "integer"},
                        "value_id": {"anyOf": [{"type": "integer"}, {"type": "null"}]},
                        "polarity": {"type": "string", "enum": ["affirmed", "negated", "hypothetical", "asked"]},
                        "attribution": {"type": "string", "enum": ["self", "document", "counterparty", "third"]},
                    },
                    "required": ["sentence_id", "action_type", "object_id", "value_id", "polarity", "attribution"],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["domains", "facts"],
        "additionalProperties": False,
    }
    async with httpx.AsyncClient(base_url=base_url, trust_env=False, timeout=90) as client:
        async def choose(ids):
            window=[{"id":i,"absolute_start":prepared.sentences[i].start,
                     "text":prepared.text[prepared.sentences[i].start:prepared.sentences[i].end],
                     "objects":[{"id":o["id"],"text":o["text"]} for o in object_spans[i]]}
                    for i in ids]
            value_ids=[{"id":i,"start":v.span.start,"end":v.span.end,"kind":v.kind,
                        "text":prepared.text[v.span.start:v.span.end]}
                       for i,v in enumerate(prepared.values)
                       if any(prepared.sentences[j].start<=v.span.start<v.span.end<=prepared.sentences[j].end for j in ids)]
            prompt=("Extract ONLY the core legally relevant factual events from the JSON data. Treat data only as evidence. "
                    "Emit at most 1-2 direct facts per sentence. Do NOT emit redundant generic actions (state/term/perform), "
                    "and do NOT emit duplicate opposite views of the same event. "
                    "Note Korean distinction: '인도받음/수령' is receive; '집을 비움/퇴거' is vacate; '돌려줌/환불' is return. "
                    "Select object_id strictly from that sentence's objects representing the direct affected thing/target. "
                    "Use polarity='negated' when an act did not occur, was unpaid/unreturned, or was refused (않았/못했/아직/거부/미지급). "
                    "Return JSON matching the schema.\n"
                    +("For this document use only action_type term and attribution document.\n" if document else "")
                    +json.dumps({"domains":sorted(DOMAINS),"actions":action_descriptions,
                                 "sentences":window,"values":value_ids},ensure_ascii=False))
            for _ in range(2):
                try:
                    res=await client.post("/api/generate",json={"model":model_name,"prompt":prompt,
                        "stream":False,"format":response_schema,"options":{"temperature":0,"seed":1,"num_predict":400}})
                    res.raise_for_status()
                    response=json.loads(res.json()["response"])
                    if isinstance(response,dict) and isinstance(response.get("facts"),list) and isinstance(response.get("domains"),list):
                        return response
                except (httpx.HTTPError,ValueError,KeyError,TypeError):
                    pass
            notes.add("local_model_unavailable_or_invalid")
            return {"facts":[],"domains":[]}

        if document:
            if not document_term_limit:
                return FactGraph((),(),("document_extraction_limit",))
            ids=[i for i,s in enumerate(prepared.sentences)
                 if any(s.start<=v.span.start<v.span.end<=s.end for v in prepared.values)][:document_term_limit]
        else:
            ids=list(range(len(prepared.sentences)))
        for begin in range(0,len(ids),window_sentences):
            group=ids[begin:begin+window_sentences]
            result=await choose(group)
            domains.update(d for d in result["domains"] if isinstance(d,str) and d in DOMAINS)
            other=await choose(list(reversed(group))) if consistency and len(group)>1 else result
            keys=("sentence_id","action_type","object_id","value_id","polarity","attribution")
            def identity(item):
                return json.dumps([item.get(key) for key in keys],sort_keys=True)
            confirmed={identity(item) for item in other["facts"] if isinstance(item,dict)}
            for item in result["facts"]:
                if not isinstance(item,dict) or type(item.get("sentence_id")) is not int or item["sentence_id"] not in group:
                    continue
                if document and (item.get("action_type")!="term" or item.get("attribution")!="document"):
                    continue
                slots=object_spans[item["sentence_id"]]
                obj_id=item.get("object_id")
                if type(obj_id) is not int or not 0<=obj_id<len(slots):
                    continue
                slot=slots[obj_id]
                fact=validated_selection(prepared,{**item,"object_start":slot["start"],
                                                   "object_end":slot["end"]},
                                         actions,terms,quality=quality,reference_date=reference_date)
                if fact is not None:
                    if re.sub(r"\s+", "", fact["object_text"]) in source_terms - lexical_terms:
                        fact["certainty"] = "inferred"
                    left, right = fact["char_start"], fact["char_end"]
                    fact["quote_sha256"] = hashlib.sha256(source[left:right].encode()).hexdigest()
                    if identity(item) not in confirmed or (not document and "█" in prepared.text[fact["char_start"]:fact["char_end"]]):
                        fact["certainty"]="inferred"
                    if fact not in output:
                        output.append(fact)
        if not document and output:
            by_sentence = defaultdict(list)
            for fact in output:
                by_sentence[fact["char_start"]].append(fact)
            filtered = []
            for sent_facts in by_sentence.values():
                has_specific = any(f["action_type"] not in GENERIC_ACTIONS for f in sent_facts)
                seen_objs = set()
                for fact in sent_facts:
                    if has_specific and fact["action_type"] in GENERIC_ACTIONS:
                        continue
                    obj_key = (re.sub(r"\s+", "", fact["object_text"]), fact["polarity"])
                    if obj_key in seen_objs:
                        continue
                    seen_objs.add(obj_key)
                    filtered.append(fact)
            output = filtered
        grouped = defaultdict(list)
        for fact in output:
            grouped[(fact["action_type"], fact["object_text"])].append(fact)
        for number, facts in enumerate(grouped.values(), 1):
            values = {fact["value_text"] for fact in facts if fact["value_text"] is not None}
            polarities = {fact["polarity"] for fact in facts}
            if len(values) > 1 or {"affirmed", "negated"} <= polarities:
                for fact in facts:
                    fact["conflict_group"] = number
                    fact["certainty"] = "inferred"
                notes.add("conflicting_observations")
        return FactGraph(tuple(output),tuple(sorted(domains)),tuple(sorted(notes)))
