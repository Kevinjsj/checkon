import argparse
import csv
import hashlib
import json
import sqlite3
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description="Read-only legal raw data integrity audit")
    parser.add_argument("--raw", required=True, type=Path)
    parser.add_argument("--reports", required=True, type=Path)
    args = parser.parse_args()
    raw = args.raw.resolve(strict=True)
    reports = args.reports.resolve()
    if not raw.is_dir():
        raise SystemExit("Raw path must be a directory")
    if reports == raw or raw in reports.parents:
        raise SystemExit("Reports must be outside the raw directory")
    databases = sorted(raw.rglob("collection_state.sqlite3"))
    if len(databases) != 1:
        raise SystemExit(f"Expected exactly one state database; found {len(databases)}. No audit performed.")
    db = databases[0]
    base = db.parent
    connection = sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only=ON")
    run = reports / ("raw_audit_" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ"))
    statuses = Counter()
    outcomes = Counter()
    kind_counts = Counter()
    duplicates = defaultdict(list)
    total_bytes = 0
    try:
        connection.execute("BEGIN")
        required = {"kind", "id", "status", "path", "sha256", "bytes"}
        columns = {r[1] for r in connection.execute("PRAGMA table_info(documents)")}
        if not required.issubset(columns):
            raise SystemExit("Unexpected documents schema. No audit performed.")
        catalogs = [dict(r) for r in connection.execute("SELECT kind,expected,complete FROM catalog")]
        run.mkdir(parents=True, exist_ok=False)
        with (run / "documents.csv").open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(["kind", "id", "collector_status", "stored_path", "actual_bytes", "actual_sha256", "audit_result"])
            cursor = connection.execute("SELECT kind,id,status,path,sha256,bytes FROM documents ORDER BY kind,id")
            for number, row in enumerate(cursor, 1):
                kind, ident, status, stored, expected_hash, expected_size = tuple(row)
                statuses[f"{kind}:{status}"] += 1
                kind_counts[kind] += 1
                problems = []
                size, digest = None, ""
                if not stored:
                    problems.append("no_path")
                else:
                    p = Path(stored)
                    candidate = p if p.is_absolute() else base / p
                    try:
                        candidate = candidate.resolve()
                        if not candidate.is_relative_to(raw):
                            problems.append("outside_raw_path")
                        elif not candidate.is_file():
                            problems.append("missing_file")
                        else:
                            hasher = hashlib.sha256()
                            size = 0
                            with candidate.open("rb") as source:
                                for chunk in iter(lambda: source.read(1024 * 1024), b""):
                                    size += len(chunk)
                                    hasher.update(chunk)
                            digest = hasher.hexdigest()
                            total_bytes += size
                            if size == 0:
                                problems.append("empty_file")
                            if expected_size is None:
                                problems.append("no_expected_size")
                            elif size != expected_size:
                                problems.append("size_mismatch")
                            if not expected_hash:
                                problems.append("no_expected_hash")
                            elif digest != str(expected_hash).lower():
                                problems.append("hash_mismatch")
                            duplicates[digest].append((kind, ident, status, stored, size))
                    except (OSError, ValueError) as exc:
                        problems.append("read_error:" + type(exc).__name__)
                if status not in ("ok", "html_review"):
                    problems.append("collector_not_complete")
                result = ";".join(problems) if problems else "integrity_match"
                outcomes.update(problems or ["integrity_match"])
                writer.writerow([kind, ident, status, stored, size, digest, result])
                if number % 1000 == 0:
                    print(f"Checked {number} records", flush=True)
        duplicate_groups = 0
        with (run / "duplicate_contents.csv").open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(["sha256", "group_size", "kind", "id", "collector_status", "path", "bytes"])
            for digest, items in duplicates.items():
                if len(items) > 1:
                    duplicate_groups += 1
                    for item in items:
                        writer.writerow([digest, len(items), *item])
        for catalog in catalogs:
            catalog["document_records"] = kind_counts[catalog["kind"]]
            catalog["count_matches"] = catalog["expected"] == catalog["document_records"]
        summary = {
            "completed_at_utc": datetime.now(timezone.utc).isoformat(),
            "raw_root": str(raw),
            "state_database": str(db),
            "relative_path_base": str(base),
            "catalogs": catalogs,
            "records": sum(kind_counts.values()),
            "collector_status_counts": dict(statuses),
            "audit_counts": dict(outcomes),
            "bytes_read": total_bytes,
            "duplicate_content_groups": duplicate_groups,
            "limitations": [
                "Integrity matches do not prove correct or complete legal content.",
                "Duplicate content is a review signal, not proof of error.",
                "HTML content, XML semantics, sidecars and catalog page contents were not validated.",
                "Files not referenced by documents were not inventoried.",
                "Stop the collector before auditing; filesystem changes are not snapshot-isolated.",
            ],
        }
        (run / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"records": summary["records"], "audit_counts": summary["audit_counts"], "duplicate_content_groups": duplicate_groups}, indent=2))
        print(f"Reports: {run}")
    finally:
        connection.close()


if __name__ == "__main__":
    main()
