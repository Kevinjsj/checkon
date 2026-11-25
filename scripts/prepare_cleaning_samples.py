import argparse
import csv
import hashlib
import json
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

PARSER_VERSION = "sample-cleaner-0.1"


class PreviewHTML(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.suppressed = []
        self.in_title = False
        self.title = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript"):
            self.suppressed.append(tag)
        if tag == "title":
            self.in_title = True
        if tag in ("p", "div", "br", "tr", "li", "h1", "h2", "h3"):
            self.parts.append("\n")
        if tag in ("td", "th"):
            self.parts.append("\t")

    def handle_endtag(self, tag):
        if self.suppressed and tag == self.suppressed[-1]:
            self.suppressed.pop()
        if tag == "title":
            self.in_title = False
        if tag in ("p", "div", "tr", "li"):
            self.parts.append("\n")

    def handle_data(self, data):
        if self.in_title:
            self.title.append(data)
        if not self.suppressed:
            self.parts.append(data)


def decode_html(data):
    for encoding in ("utf-8-sig", "cp949", "euc-kr"):
        try:
            return data.decode(encoding), encoding
        except UnicodeDecodeError:
            pass
    raise ValueError("unsupported_encoding")


def tree(node):
    return {
        "tag": node.tag,
        "attributes": dict(node.attrib),
        "text": node.text,
        "tail": node.tail,
        "children": [tree(child) for child in node],
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--raw", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--per-group", type=int, default=10)
    args = parser.parse_args()
    if not 1 <= args.per_group <= 100:
        raise SystemExit("per-group must be between 1 and 100")
    raw = args.raw.resolve(strict=True)
    output = args.output.resolve()
    if output == raw or raw in output.parents:
        raise SystemExit("Output must be outside raw")
    dbs = list(raw.rglob("collection_state.sqlite3"))
    if len(dbs) != 1:
        raise SystemExit(f"Expected one state database, found {len(dbs)}")
    from defusedxml import ElementTree as SafeET
    db = dbs[0]
    conn = sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only=ON")
    groups = (("law", "ok"), ("prec", "ok"), ("prec", "html_review"))
    selected = []
    try:
        conn.execute("BEGIN")
        for kind, status in groups:
            rows = conn.execute(
                "SELECT kind,id,status,path,sha256,metadata FROM documents "
                "WHERE kind=? AND status=? ORDER BY CAST(id AS INTEGER),id",
                (kind, status),
            ).fetchall()
            n = min(len(rows), args.per_group)
            indices = [0] if n == 1 else [i * (len(rows)-1)//(n-1) for i in range(n)]
            if n:
                selected.extend(rows[i] for i in indices)
    finally:
        conn.close()
    run = output / ("cleaning_sample_" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ"))
    run.mkdir(parents=True, exist_ok=False)
    counts = Counter()
    with (run / "review.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(["kind", "id", "collector_status", "result", "output_file", "detail"])
        for row in selected:
            kind, ident, status = row["kind"], row["id"], row["status"]
            name = ""
            detail = ""
            try:
                if kind not in ("law", "prec") or not str(ident).isdigit():
                    raise ValueError("invalid_document_identifier")
                source = (db.parent / row["path"]).resolve()
                if not source.is_relative_to(raw) or not source.is_file():
                    raise ValueError("invalid_source_path")
                if source.stat().st_size > 50 * 1024 * 1024:
                    raise ValueError("sample_file_exceeds_50MiB")
                data = source.read_bytes()
                digest = hashlib.sha256(data).hexdigest()
                if digest != row["sha256"]:
                    raise ValueError("source_hash_mismatch")
                record = {
                    "kind": kind, "document_id": ident,
                    "collector_status": status,
                    "source_relative_path": source.relative_to(raw).as_posix(),
                    "source_sha256": digest, "parser_version": PARSER_VERSION,
                    "created_at_utc": datetime.now(timezone.utc).isoformat(),
                    "review_status": "human_review_required",
                    "production_ready": False,
                }
                if status == "html_review":
                    text, encoding = decode_html(data)
                    html = PreviewHTML()
                    html.feed(text)
                    html.close()
                    lines = [line.strip() for line in "".join(html.parts).splitlines()]
                    record.update({
                        "format": "html", "encoding_used": encoding,
                        "page_title": "".join(html.title).strip(),
                        "preview_text": "\n".join(line for line in lines if line),
                        "warning": "Preview only. Tables, hidden content, notices and real judgment content require review.",
                    })
                    result = "html_preview_created"
                else:
                    root = SafeET.fromstring(data)
                    tag_counts = Counter(node.tag for node in root.iter())
                    record.update({
                        "format": "xml", "root_tag": root.tag,
                        "tag_counts": dict(tag_counts),
                        "xml_tree": tree(root),
                        "warning": "XML tree extraction only; article mapping and embedded HTML are not normalized.",
                    })
                    result = "xml_tree_created"
                name = f"{kind}_{ident}.json"
                (run / name).write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
            except Exception as exc:
                result = "held"
                detail = type(exc).__name__ + ": " + str(exc)[:250]
            counts[result] += 1
            writer.writerow([kind, ident, status, result, name, detail])
            print(f"{kind} {ident}: {result}", flush=True)
    summary = {
        "parser_version": PARSER_VERSION,
        "selected_records": len(selected), "counts": dict(counts),
        "sampling": "Evenly spaced document IDs per kind/status; not statistically representative.",
        "production_ready": False,
        "notes": ["No original files or database records changed.", "No model calls or network access.", "All outputs require review before full normalization."],
    }
    (run / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    print(f"Reports: {run}")


if __name__ == "__main__":
    main()
