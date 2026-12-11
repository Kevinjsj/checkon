"""Split uploaded text into packets and blocks used by the risk scanner."""

import re

ARTICLE = re.compile(r"^\s*제\s*(\d+)\s*조(?:\s*의\s*(\d+))?\s*(?:[（(]([^）)]+)[）)])?")
TITLE = re.compile(r"^[가-힣A-Za-z0-9 ·()]{0,26}(?:계약서|약정서|차용증|특약사항|동의서|확인서)$")
PARTIES = re.compile(r"(?:이하\s*[「『“\"']|당사자\s*[:：]|(?:임대인|임차인|채권자|채무자|사용자|근로자)\s*[:：])")
SIGNATURE = re.compile(r"(?:서명|날인)\s*[:：)]|^\s*[（(]\s*인\s*[）)]")
DATE = re.compile(r"^\s*\d{4}\s*[년.-]\s*\d{1,2}\s*[월.-]\s*\d{1,2}\s*일?")
CATEGORIES = {
    "parties": ("당사자", "임대인", "사용자", "채권자"),
    "scope": ("목적", "대상", "적용범위"),
    "duration": ("기간", "갱신", "유효"),
    "payments": ("금액", "보증금", "대금", "임금"),
    "performance": ("이행", "인도", "제공"),
    "termination": ("해지", "해제", "종료"),
    "penalties": ("위약", "배상", "손해"),
    "deadlines": ("기한", "납기", "통지"),
    "interest": ("이자", "연체", "지연손해금"),
    "disputes": ("분쟁", "관할", "소송"),
    "privacy": ("개인정보", "비밀", "제공 동의"),
    "signatures": ("서명", "날인"),
    "special": ("특약", "별첨", "부칙"),
}


def split_packets(document: str, title_terms: set[str]):
    lines = document.splitlines()
    start, article_number, saw_signature, saw_date = 0, 0, False, False
    packets = []
    explicit = False
    for index, line in enumerate(lines):
        stripped = line.strip()
        article = ARTICLE.match(line)
        title = bool(TITLE.fullmatch(stripped)) or stripped in title_terms
        date = bool(DATE.match(line))
        signature = bool(SIGNATURE.search(line))
        if index > start and (
            title or (article and int(article[1]) == 1 and article_number > 1) or PARTIES.search(line)
        ) and any(chunk.strip() for chunk in lines[start:index]):
            window = "\n".join(lines[index:min(len(lines), index + 5)])
            score = (5 if title else 0) + (3 if PARTIES.search(window) else 0)
            score += 3 if saw_signature and SIGNATURE.search(window) else 0
            score += 2 if article and int(article[1]) == 1 and article_number > 1 else 0
            score += 1 if not lines[index - 1].strip() else 0
            score += 1 if saw_date and (date or any(DATE.match(item) for item in lines[index:index + 5])) else 0
            # A title near the very start belongs to the initial header.
            if score >= 5 and (title or index - start > 1 or article_number or saw_signature or packets):
                packets.append(("\n".join(lines[start:index]), explicit))
                start, explicit = index, title
                article_number, saw_signature, saw_date = 0, False, False
        if article:
            article_number = int(article[1])
        saw_signature |= signature
        saw_date |= date
    remainder = "\n".join(lines[start:]).strip()
    if remainder:
        packets.append((remainder, explicit))
    return packets


def _block(kind, content, title="", number=None, note=None):
    subject = title or content
    categories = [key for key, words in CATEGORIES.items() if any(word in subject for word in words)]
    if title and not categories:
        categories = [key for key, words in CATEGORIES.items() if any(word in content for word in words)]
    if kind == "signature" and "signatures" not in categories:
        categories.append("signatures")
    return {"kind": kind, "text": content, "title": title, "number": number,
            "categories": categories or ["other"], "note": note}


def split_blocks(packet: str):
    lines = packet.splitlines()
    starts = [(index, match) for index, line in enumerate(lines) if (match := ARTICLE.match(line))]
    if not starts:
        return [_block("signature" if SIGNATURE.search(p) else "paragraph", p)
                for paragraph in re.split(r"\n\s*\n", packet) if (p := paragraph.strip())]
    blocks = []
    if starts[0][0]:
        header = "\n".join(lines[:starts[0][0]]).strip()
        if header:
            blocks.append(_block("header", header))
    prior = None
    for offset, (start, match) in enumerate(starts):
        end = starts[offset + 1][0] if offset + 1 < len(starts) else len(lines)
        number, suffix = int(match[1]), int(match[2] or 0)
        note = None
        if prior and not ((number == prior[0] + 1 and suffix == 0)
                          or (number == prior[0] and suffix == prior[1] + 1)):
            note = "조 번호 연속성을 확인하세요."
        signature = next((index for index in range(start + 1, end) if SIGNATURE.search(lines[index])), end)
        content = "\n".join(lines[start:signature]).strip()
        label = str(number) + (f"의{suffix}" if suffix else "")
        blocks.append(_block("article", content, match[3] or "", label, note))
        if signature < end:
            blocks.append(_block("signature", "\n".join(lines[signature:end]).strip()))
        prior = (number, suffix)
    return blocks


def scan_blocks(blocks, patterns):
    """Scan split document blocks against regex risk patterns (capped at 30 hits)."""
    compiled = []
    for pattern in patterns:
        try:
            compiled.append((pattern, re.compile(pattern.get("regex") or pattern["pattern"])))
        except (KeyError, TypeError, re.error):
            continue
    risks = []
    for block in blocks:
        for pattern, expression in compiled:
            match = expression.search(block["text"])
            if match and len(risks) < 30:
                risks.append({
                    "label": pattern.get("label") or pattern.get("desc") or "확인할 조항",
                    "level": pattern.get("level", "review"),
                    "match": match.group()[:160],
                })
    return risks


def prepare_document(document, signals, classifier):
    """Split a document into packets/blocks and merge adjacent matching packets."""
    titles = {row["signal_value"] for row in signals if row["signal_type"] == "title"}
    packets = []
    for packet, explicit in split_packets(document, titles):
        code, confidence, evidence = classifier(packet, signals)
        if packets and not explicit and packets[-1]["type"] == code:
            merged = packets[-1]["text"] + "\n" + packet
            packets[-1].update(text=merged, blocks=split_blocks(merged))
        else:
            packets.append({
                "type": code,
                "confidence": confidence,
                "signals": evidence,
                "text": packet,
                "blocks": split_blocks(packet),
            })
    return {"packets": packets}

