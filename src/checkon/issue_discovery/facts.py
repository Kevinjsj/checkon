"""Prepare masked spans and verify model selections against the input."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
import hashlib
import re

DOMAINS = frozenset("civil criminal tax admin family labor real_estate consumer finance other".split())
SENSITIVE = re.compile(r"(?i)[\w.+-]+@[\w.-]+\.[a-z]{2,}|(?<!\d)\d{6}[- ]?[1-8]\d{6}(?!\d)|"
                       r"(?<!\d)(?:\+82[- ]?)?0\d{1,2}[- ]?\d{3,4}[- ]?\d{4}(?!\d)|"
                       r"(?<!\d)\d{2,6}(?:[- ]\d{2,6}){2,4}(?!\d)")
SPEAKER = re.compile(r"(?m)^([^:\n]{1,32}):(?=\s|\S)")
VALUE = re.compile(r"(?P<date>(?:(?:19|20)\d{2}년\s*)?\d{1,2}월\s*\d{1,2}일|지난달|작년\s*\d{1,2}월)"
                   r"|(?P<quantity>(?:\d[\d,]*(?:\.\d+)?|[일이삼사오육칠팔구십백천만억]+)\s*"
                   r"(?:만\s*원|천\s*원|원|개월|일|주|시간|년|%))")
QUANTITY = re.compile(r"(?P<num>\d+(?:,\d{3})*(?:\.\d+)?|[일이삼사오육칠팔구십백천만억]+?)\s*"
                      r"(?P<unit>만\s*원|천\s*원|원|개월|일|주|시간|년|%)")
KOREAN_DIGITS = dict(zip("일이삼사오육칠팔구", range(1, 10)))
KOREAN_RANKS = {"십": 10, "백": 100, "천": 1000}


@dataclass(frozen=True)
class Span:
    start: int
    end: int


@dataclass(frozen=True)
class Value:
    span: Span
    kind: str


@dataclass(frozen=True)
class Prepared:
    text: str
    sentences: tuple[Span, ...]
    values: tuple[Value, ...]
    source_sha256: str


def mask(value: str) -> str:
    """Preserve offsets across privacy masking."""
    value = SENSITIVE.sub(lambda match: "█" * len(match[0]), value)
    return SPEAKER.sub(lambda match: re.sub(r"\S", "█", match[1]) + ":", value)


def prepare(source: str) -> Prepared:
    masked = mask(source)
    sentences = tuple(Span(m.start(), m.end()) for m in
                      re.finditer(r".*?(?:[.!?。！？](?=\s|$)|$)", masked, re.MULTILINE)
                      if m[0].strip())
    values = tuple(Value(Span(m.start(), m.end()), m.lastgroup or "") for m in VALUE.finditer(masked))
    return Prepared(masked, sentences, values, hashlib.sha256(source.encode()).hexdigest())


def date_value(raw: str, reference: date):
    if raw == "지난달":
        month = 12 if reference.month == 1 else reference.month - 1
        return date(reference.year - (reference.month == 1), month, 1), "relative_resolved"
    if match := re.fullmatch(r"작년\s*(\d{1,2})월", raw):
        month = int(match[1])
        return (date(reference.year-1, month, 1), "relative_resolved") if 1<=month<=12 else (None,"none")
    match = re.fullmatch(r"(?:(\d{4})년\s*)?(\d{1,2})월\s*(\d{1,2})일", raw)
    if not match:
        return None, "none"
    year, month, day = match.groups()
    if not year:
        try:
            date(2000, int(month), int(day))
        except ValueError:
            return None, "none"
        return None, "year_missing"
    try:
        return date(int(year), int(month), int(day)), "exact"
    except ValueError:
        return None, "none"


def korean_small_number(raw: str) -> int | None:
    """Read unambiguous Sino-Korean numbers through the thousands position."""
    if not raw or any(ch not in KOREAN_DIGITS and ch not in KOREAN_RANKS for ch in raw):
        return None
    subtotal, pending, last_rank = 0, None, 10000
    for ch in raw:
        if ch in KOREAN_DIGITS:
            if pending is not None:
                return None
            pending = KOREAN_DIGITS[ch]
            continue
        rank = KOREAN_RANKS[ch]
        if rank >= last_rank:
            return None
        subtotal += (pending or 1) * rank
        pending, last_rank = None, rank
    return subtotal + (pending or 0)


def quantity_value(raw: str) -> tuple[Decimal | int | None, str | None]:
    match = QUANTITY.fullmatch(raw)
    if not match:
        return None, None
    num, unit = match.group("num", "unit")
    if num[0].isdigit():
        return Decimal(num.replace(",", "")), unit
    return korean_small_number(num), unit


def validated_selection(prepared: Prepared, selection: dict, allowed_actions: set[str],
                        allowed_objects: set[str], *, quality: str,
                        reference_date: date | None = None) -> dict | None:
    """Accept only located facts and known objects; never store free model text."""
    action = selection.get("action_type")
    index = selection.get("sentence_id")
    if (type(index) is not int or not 0 <= index < len(prepared.sentences)
            or not isinstance(action, str) or action not in allowed_actions or action == "other"):
        return None
    sentence = prepared.sentences[index]
    start,end = selection.get("object_start"),selection.get("object_end")
    if type(start) is not int or type(end) is not int or not sentence.start <= start < end <= sentence.end:
        return None
    obj = prepared.text[start:end]
    if "█" in obj or re.sub(r"\s+", "", obj) not in allowed_objects:
        return None
    value_id = selection.get("value_id")
    value = None
    if type(value_id) is int and 0 <= value_id < len(prepared.values):
        span = prepared.values[value_id].span
        if sentence.start <= span.start < span.end <= sentence.end:
            value = prepared.values[value_id]
    polarity = selection.get("polarity")
    if polarity not in ("affirmed","negated","hypothetical","asked"):
        return None
    attribution = selection.get("attribution")
    if attribution not in ("self","document","counterparty","third"):
        return None
    value_text=prepared.text[value.span.start:value.span.end] if value else None
    quantity,unit=quantity_value(value_text) if value and value.kind=="quantity" else (None,None)
    when,date_status=date_value(value_text,reference_date) if value and value.kind=="date" and reference_date else (None,"none")
    return {"action_type": action,"object_text":obj,"object_char_start":start,"object_char_end":end,
            "polarity":polarity,"attribution":attribution,
            "certainty":"stated" if quality!="low" and value and polarity=="affirmed"
                        and attribution in {"self","document"} else "inferred",
            "value_text":value_text,"value_num":quantity,"unit":unit,
            "value_date":when,"date_status":date_status,
            "date_raw":value_text if value and value.kind=="date" else None,
            "char_start":sentence.start,"char_end":sentence.end}
