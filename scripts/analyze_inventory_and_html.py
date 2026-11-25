import collections
import json
import pathlib
import re

raw = pathlib.Path("data/legal_raw")
by_category = collections.Counter()
html_files = []

for p in raw.rglob("*"):
    if not p.is_file():
        continue
    rel = p.relative_to(raw).as_posix()
    parts = p.relative_to(raw).parts

    if rel.endswith(".meta.json"):
        by_category["meta.json 사이드카"] += 1
    elif rel.startswith("collection_state.sqlite3"):
        by_category["DB 파일"] += 1
    elif "/lists/" in f"/{rel}":
        by_category["목록 XML"] += 1
    elif parts[0] == "law" and p.suffix == ".xml":
        by_category["법령 XML"] += 1
    elif parts[0] == "prec" and p.suffix == ".xml":
        by_category["판례 XML"] += 1
    elif parts[0] == "prec" and p.suffix == ".html":
        by_category["HTML"] += 1
        if len(html_files) < 15:
            html_files.append(p)
    else:
        by_category["기타"] += 1

print("=== 인벤토리 수량 분류표 ===")
total = 0
for k, v in sorted(by_category.items(), key=lambda x: -x[1]):
    print(f"{k}: {v:,}")
    total += v
print(f"합계: {total:,}")

print("\n=== 대표 HTML 샘플 10건 분석 ===")
sample_625857 = raw / "prec" / "bodies" / "000625" / "625857.html"
samples = [sample_625857] + [f for f in html_files if f != sample_625857][:9]

results = []
for s in samples:
    text = s.read_text(encoding="utf-8", errors="replace")
    scripts = re.findall(r"<script.*?</script>", text, flags=re.DOTALL | re.IGNORECASE)
    iframes = re.findall(r"<iframe.*?>", text, flags=re.DOTALL | re.IGNORECASE)
    no_script = re.sub(r"<script.*?</script>", "", text, flags=re.DOTALL | re.IGNORECASE)
    no_style = re.sub(r"<style.*?</style>", "", no_script, flags=re.DOTALL | re.IGNORECASE)
    no_tags = re.sub(r"<.*?>", " ", no_style).strip()
    clean_text = " ".join(no_tags.split())

    src_match = re.search(r'src\s*=\s*["\'](.*?)["\']', text)
    src_url = src_match.group(1) if src_match else None

    # script 내 JSON 또는 유의미 데이터 확인
    script_content = " ".join(scripts)
    has_json_obj = bool(re.search(r"\{\s*['\"].*?:\s*['\"].*?\}", script_content))

    results.append({
        "path": s.relative_to(raw).as_posix(),
        "bytes": s.stat().st_size,
        "script_count": len(scripts),
        "iframe_count": len(iframes),
        "visible_chars": len(clean_text),
        "visible_preview": clean_text[:50],
        "iframe_src": src_url,
        "script_has_json": has_json_obj,
    })

print(json.dumps(results, ensure_ascii=False, indent=2))

# 50,540건 전체에서 iframe 없는 파일이나 본문 텍스트가 있는 파일이 존재하는지 검사
print("\n=== 50,540건 전체 HTML 구조 패턴 검사 ===")
iframe_count = 0
has_body_text_count = 0
total_html = 0
for p in (raw / "prec" / "bodies").rglob("*.html"):
    total_html += 1
    t = p.read_text(encoding="utf-8", errors="replace")
    if "<iframe" in t.lower():
        iframe_count += 1
    # script/style 제외하고 가시 텍스트가 20자 이상 있는지
    t_no_sc = re.sub(r"<(script|style).*?</\1>", "", t, flags=re.DOTALL | re.IGNORECASE)
    t_clean = re.sub(r"<.*?>", " ", t_no_sc).strip()
    if len(t_clean) >= 20:
        has_body_text_count += 1

print(f"전체 HTML 파일 수: {total_html:,}")
print(f"iframe 태그 포함 파일 수: {iframe_count:,}")
print(f"가시 텍스트 20자 이상 파일 수: {has_body_text_count:,}")

