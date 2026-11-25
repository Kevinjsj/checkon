"""data/legal_raw 전체 인벤토리 (읽기 전용).

- 원천 폴더의 모든 파일을 표본 절단 없이 순회해 바이트·SHA-256을 기록한다.
- collection_state.sqlite3는 원본을 열지 않고 임시 복사본을 읽는다.
- 원본 파일은 읽기 모드로만 연다. 쓰기·이동·삭제를 하지 않는다.
- 개별 파일 실패는 invalid/partial로 기록하고 전체 실행을 계속한다.

사용:
    python scripts/inventory_legal_raw.py
    python scripts/inventory_legal_raw.py --baseline artifacts/inventory_files.csv.gz
"""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RAW = ROOT / "data" / "legal_raw"
DEFAULT_OUT = ROOT / "artifacts"
STATE_DB = "collection_state.sqlite3"
CHUNK = 1024 * 1024

# 인벤토리 대조 기준 (수량·무결성 기준, 의미적 정확성 기준 아님)
EXPECTED = {
    "law_ok": 5632,
    "prec_xml_ok": 125354,
    "prec_html_review": 50540,
    "documents_total": 181526,
}


class _VisibleText(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip = 0
        self.title: list[str] = []
        self.text: list[str] = []
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        if tag == "title":
            self._in_title = True

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip:
            self._skip -= 1
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._skip:
            return
        data = data.strip()
        if not data:
            return
        (self.title if self._in_title else self.text).append(data)


def classify(path: Path) -> str:
    rel = path.as_posix()
    name = path.name
    if name.endswith(".meta.json"):
        return "meta_json"
    if name.startswith(STATE_DB):
        return "state_db"
    if "/lists/" in f"/{rel}":
        return f"{path.parts[0]}_list_xml" if path.suffix == ".xml" else "list_other"
    if path.parts[0] == "law" and path.suffix == ".xml":
        return "law_xml"
    if path.parts[0] == "prec" and path.suffix == ".xml":
        return "prec_xml"
    if path.parts[0] == "prec" and path.suffix == ".html":
        return "prec_html"
    return f"other{path.suffix or '_noext'}"


def inspect(args: tuple[str, str]) -> dict:
    raw_root, rel = args
    path = Path(raw_root) / rel
    rec = {"path": rel, "format": classify(Path(rel)), "bytes": None, "sha256": "",
           "status": "ok", "reason": ""}
    try:
        h = hashlib.sha256()
        data = bytearray()
        keep = rec["format"] in ("law_xml", "prec_xml", "prec_html", "meta_json",
                                 "law_list_xml", "prec_list_xml")
        with open(path, "rb") as f:  # 읽기 전용
            while chunk := f.read(CHUNK):
                h.update(chunk)
                if keep:
                    data += chunk
        rec["bytes"] = path.stat().st_size
        rec["sha256"] = h.hexdigest()
    except OSError as exc:
        rec.update(status="invalid", reason=f"read_error:{type(exc).__name__}")
        return rec

    fmt = rec["format"]
    try:
        if fmt.endswith("xml"):
            if not data.strip():
                rec.update(status="invalid", reason="empty_xml")
            else:
                root = ET.fromstring(bytes(data))
                if len(root) == 0 and not (root.text or "").strip():
                    rec.update(status="partial", reason="xml_root_empty")
        elif fmt == "meta_json":
            meta = json.loads(bytes(data).decode("utf-8"))
            rec["meta_sha256"] = meta.get("sha256", "")
            rec["meta_bytes"] = meta.get("bytes")
        elif fmt == "prec_html":
            p = _VisibleText()
            p.feed(bytes(data).decode("utf-8", errors="replace"))
            if not p.title and not p.text:
                rec.update(status="partial", reason="html_title_and_body_empty")
    except ET.ParseError:
        rec.update(status="invalid", reason="xml_parse_error")
    except (ValueError, UnicodeDecodeError):
        rec.update(status="invalid", reason="parse_error")
    return rec


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(CHUNK):
            h.update(chunk)
    return h.hexdigest()


def read_state_db(raw: Path) -> dict[str, dict]:
    """원본 DB를 직접 열지 않고 임시 폴더로 복사한 뒤 읽는다."""
    src = raw / STATE_DB
    with tempfile.TemporaryDirectory() as tmp:
        for suffix in ("", "-wal", "-shm"):
            s = raw / f"{STATE_DB}{suffix}"
            if s.exists():
                shutil.copyfile(s, Path(tmp) / s.name)
        con = sqlite3.connect(Path(tmp, src.name))
        try:
            rows = con.execute(
                "SELECT kind, id, status, path, sha256, bytes FROM documents"
            ).fetchall()
        finally:
            con.close()
    docs = {}
    for kind, ident, status, p, sha, size in rows:
        docs[Path(p).as_posix()] = {"kind": kind, "id": ident, "status": status,
                                     "sha256": sha, "bytes": size}
    return docs


def load_baseline(path: Path) -> dict[str, str]:
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8", newline="") as f:
        return {r["path"]: r["sha256"] for r in csv.DictReader(f)}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--raw", type=Path, default=DEFAULT_RAW)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--baseline", type=Path, help="이전 inventory_files.csv(.gz)")
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    a = ap.parse_args()

    raw = a.raw.resolve(strict=True)
    out = a.out.resolve()
    if out == raw or raw in out.parents:
        print("[FAIL] 출력 폴더는 원천 폴더 밖이어야 합니다.")
        return 2
    out.mkdir(parents=True, exist_ok=True)
    started = time.time()

    state_before = {s.name: (s.stat().st_size, sha256_file(s))
                    for s in raw.glob(f"{STATE_DB}*")}
    docs = read_state_db(raw)

    rels = sorted(p.relative_to(raw).as_posix() for p in raw.rglob("*") if p.is_file())
    print(f"files: {len(rels)}", flush=True)

    records: list[dict] = []
    with ProcessPoolExecutor(max_workers=a.workers) as ex:
        for i, rec in enumerate(ex.map(inspect, ((str(raw), r) for r in rels), chunksize=512), 1):
            records.append(rec)
            if i % 20000 == 0:
                print(f"  {i}/{len(rels)}", flush=True)

    by_path = {r["path"]: r for r in records}
    by_format = Counter(r["format"] for r in records)
    bytes_by_format = Counter()
    for r in records:
        bytes_by_format[r["format"]] += r["bytes"] or 0

    # 1) 수집 DB 기록 대비 해시 대조
    hash_mismatch, missing = [], []
    for p, d in docs.items():
        r = by_path.get(p)
        if r is None:
            missing.append(p)
        elif r["sha256"] != d["sha256"] or r["bytes"] != d["bytes"]:
            hash_mismatch.append(p)
    # 2) meta.json 기록 대비 해시 대조
    meta_mismatch = []
    for r in records:
        if r["format"] != "meta_json" or "meta_sha256" not in r:
            continue
        body = r["path"][: -len(".meta.json")]
        target = next((by_path[body + ext] for ext in (".xml", ".html") if body + ext in by_path), None)
        if target and (target["sha256"] != r["meta_sha256"] or target["bytes"] != r["meta_bytes"]):
            meta_mismatch.append(target["path"])
    # 3) 이전 스냅샷 대비 변경
    baseline_diff = None
    if a.baseline:
        base = load_baseline(a.baseline)
        current = {r["path"]: r["sha256"] for r in records if not r["path"].startswith(STATE_DB)}
        base = {k: v for k, v in base.items() if not k.startswith(STATE_DB)}
        baseline_diff = {
            "baseline": str(a.baseline),
            "changed": sorted(p for p in base.keys() & current.keys() if base[p] != current[p]),
            "removed": sorted(base.keys() - current.keys()),
            "added": sorted(current.keys() - base.keys()),
        }

    status_counts = Counter(f"{d['kind']}:{d['status']}" for d in docs.values())
    invalid = [{"path": r["path"], "status": r["status"], "reason": r["reason"]}
               for r in records if r["status"] != "ok"]
    reason_counts = Counter(f"{i['status']}:{i['reason']}" for i in invalid)

    state_after = {s.name: (s.stat().st_size, sha256_file(s))
                   for s in raw.glob(f"{STATE_DB}*")}
    actual = {
        "law_ok": status_counts.get("law:ok", 0),
        "prec_xml_ok": status_counts.get("prec:ok", 0),
        "prec_html_review": status_counts.get("prec:html_review", 0),
        "documents_total": len(docs),
    }
    hash_changed = len(hash_mismatch) + len(missing)
    if baseline_diff:
        hash_changed += len(baseline_diff["changed"]) + len(baseline_diff["removed"])

    report = {
        "total_files": len(records),
        "total_bytes": sum(r["bytes"] or 0 for r in records),
        "by_format": dict(sorted(by_format.items())),
        "bytes_by_format": dict(sorted(bytes_by_format.items())),
        "hash_changed": hash_changed,
        "invalid_files": invalid,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "raw_root": str(raw),
        "elapsed_seconds": round(time.time() - started, 1),
        "expected_counts": EXPECTED,
        "actual_counts": actual,
        "counts_match": actual == EXPECTED,
        "collector_status_counts": dict(sorted(status_counts.items())),
        "invalid_reason_counts": dict(sorted(reason_counts.items())),
        "hash_checks": {
            "state_db_records": len(docs),
            "state_db_hash_mismatch": len(hash_mismatch),
            "state_db_missing_files": len(missing),
            "meta_json_hash_mismatch": len(meta_mismatch),
            "mismatch_samples": (hash_mismatch + missing + meta_mismatch)[:50],
            "baseline": None if baseline_diff is None else {
                "baseline": baseline_diff["baseline"],
                "changed": len(baseline_diff["changed"]),
                "removed": len(baseline_diff["removed"]),
                "added": len(baseline_diff["added"]),
                "samples": (baseline_diff["changed"] + baseline_diff["removed"])[:50],
            },
        },
        "state_db_unchanged_during_run": {
            "collection_state.sqlite3": state_before.get(STATE_DB) == state_after.get(STATE_DB),
            "all_files": state_before == state_after,
        },
        "limitations": [
            "수량·해시 대조는 무결성 기준이며 법률 내용의 의미적 정확성을 보증하지 않는다.",
            "HTML은 script/style을 제외한 가시 텍스트 유무만 검사했다.",
            "XML은 형식(well-formed)과 루트 비어 있음만 검사했다.",
            "state DB의 -wal/-shm 파일은 수집기 동작 시 변할 수 있어 해시 변경 집계에서 제외했다.",
        ],
    }
    (out / "inventory_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    with gzip.open(out / "inventory_files.csv.gz", "wt", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["path", "format", "bytes", "sha256", "status", "reason"])
        for r in records:
            w.writerow([r["path"], r["format"], r["bytes"], r["sha256"], r["status"], r["reason"]])

    print(json.dumps({k: report[k] for k in ("total_files", "total_bytes", "hash_changed",
                                             "counts_match", "invalid_reason_counts",
                                             "state_db_unchanged_during_run")},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())

