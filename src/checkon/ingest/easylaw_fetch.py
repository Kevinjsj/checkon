"""Collect Easylaw explanations from the official CSO API and optionally index them."""

import argparse
from collections import Counter
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import time
from uuid import uuid4

import httpx
from pydantic import ValidationError

from checkon.ingest.easylaw import Entry, import_export
from checkon.settings import PROJECT_ROOT, get_settings

BASE = "https://open.easylaw.go.kr/api/lifelawinfo/"
LEGACY_DOMAINS = {"3": "lease", "12": "employment", "4": "loan"}
RULE_IDS = ("csmSeq", "ccfNo", "cciNo", "cnpClsNo")
PAGE_SIZE = 50


class FetchError(RuntimeError):
    pass


class PlainText(HTMLParser):
    """Keep paragraph breaks while removing markup and non-content nodes."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden = None

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self.hidden = tag
        elif not self.hidden and tag in {"br", "p", "div", "li", "tr", "h2", "h3", "h4"}:
            self.parts.append("\n\n")

    def handle_endtag(self, tag):
        if self.hidden == tag:
            self.hidden = None
        elif not self.hidden and tag in {"p", "div", "li", "tr", "h2", "h3", "h4"}:
            self.parts.append("\n\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)

    def result(self):
        return "\n\n".join(part.strip() for part in re.split(r"\n\s*\n", "".join(self.parts)) if part.strip())


def response_items(payload):
    try:
        response = payload["response"]
        code = str(response["header"]["resultCode"])
    except (KeyError, TypeError):
        raise FetchError("response_envelope") from None
    if code != "00":
        raise FetchError(f"api_{code}" if re.fullmatch(r"\d{1,4}", code) else "api_error")
    try:
        body = response["body"]
        count = int(body["totalCount"])
        items = (body["items"] or {}).get("item") or []
        if isinstance(items, dict):
            items = [items]
        if not isinstance(items, list) or not all(isinstance(row, dict) for row in items) or count < len(items):
            raise ValueError
    except (KeyError, TypeError, ValueError, AttributeError):
        raise FetchError("response_items") from None
    return count, items


class Collector:
    def __init__(self, client, key, raw_dir, *, pause=time.sleep):
        self.client, self.key, self.raw_dir, self.pause = client, key, raw_dir, pause
        self.request_no = 0
        self.raw_offset = max((int(p.name.split("-", 1)[0]) for p in raw_dir.glob("[0-9]*-*.json")
                               if p.name.split("-", 1)[0].isdigit()), default=0)

    def request(self, method, **params):
        for attempt in range(3):
            if self.request_no:
                self.pause(0.35 * (attempt + 1))
            self.request_no += 1
            try:
                reply = self.client.get(BASE + method + ".do", params={"type": "json", **params},
                                        headers={"SERVICE-KEY": self.key})
                status = reply.status_code
            except httpx.TransportError:
                error = "network"
                continue
            if status == 429 or status >= 500:
                error = f"http_{status}"
                continue
            if status != 200:
                raise FetchError(f"http_{status}")
            # Apply the same redaction to the archived response and the parser input.
            raw = reply.content.replace(self.key.encode(), b"[redacted]")
            try:
                payload = json.loads(raw)
            except ValueError:
                raise FetchError("invalid_json") from None
            result = response_items(payload)
            (self.raw_dir / f"{self.raw_offset + self.request_no:04d}-{method}.json").write_bytes(raw)
            return result
        raise FetchError(error)

    def pages(self, method, **params):
        collected = []
        expected = None
        for page in range(1, 51):
            total, items = self.request(method, pageNo=page, numOfRows=PAGE_SIZE, **params)
            if expected is not None and total != expected:
                raise FetchError("total_changed_during_paging")
            expected = total
            collected.extend(items)
            if len(collected) >= total:
                if len(collected) != total:
                    raise FetchError("page_count_mismatch")
                return collected
            if not items:
                raise FetchError("incomplete_page")
        raise FetchError("page_limit")


def identifiers(row, fields=RULE_IDS):
    values = tuple(str(row.get(field, "")) for field in fields)
    if not all(re.fullmatch(r"[0-9]{1,13}", value) for value in values):
        raise FetchError("invalid_identifier")
    return values


def collect_area(api, area, domain, domain_label=""):
    count, tree = api.request("getLifeInterrestRuleAreaClassList", csmSeq=area)
    if count != len(tree):
        raise FetchError("incomplete_rule_tree")
    active = {identifiers(row) for row in tree if row.get("cls") == "CNPCLS" and row.get("srvYn") == "Y"}
    if not active:
        return [], []
    bodies = api.pages("getLifeInterrestRuleSummaryItem", getGbn=1, csmSeq=area)
    entries, failures, found = [], [], set()
    for row in bodies:
        try:
            key = identifiers(row)
            if key not in active or key in found:
                continue
            parser = PlainText()
            parser.feed(row["ov"])
            parser.close()
            content = parser.result()
            title = row["title"]
            if not content:
                raise FetchError("empty_explanation")
            url = row.get("cnpClsNmLink")
            if not isinstance(url, str) or not re.match(r"^https://(?:www\.)?easylaw\.go\.kr/", url):
                url = None
            entries.append(Entry(source_id=":".join(key), title=title, domain=domain,
                                 domain_label=domain_label,
                                 sections=[{"heading": title, "content": content}], source_url=url))
            found.add(key)
        except (FetchError, KeyError, ValidationError, TypeError, AttributeError):
            failures.append(f"{area}:invalid_explanation")
    failures.extend(f"{area}:{':'.join(key)}:missing_explanation" for key in sorted(active - found))
    return entries, failures


def collect(api, *, sample=False, checkpoint=None, progress=None, category_codes=None):
    classes = api.pages("getLifeClassList")
    categories = [(identifiers(row, ("csmAstSeq",))[0], row["astNm"])
                  for row in classes if row.get("astNm") and
                  (category_codes is None or str(row.get("csmAstSeq")) in category_codes)]
    failures = []
    areas = {}
    area_names = {}
    for category, category_name in categories:
        try:
            rows = api.pages("getLifeAreaList", getGbn=1, csmAstSeq=category)
            for row in rows:
                area = identifiers(row, ("csmSeq",))[0]
                areas.setdefault(area, LEGACY_DOMAINS.get(category, category))
                area_names.setdefault(area, category_name)
        except FetchError as exc:
            failures.append(f"category:{category}:{exc}")
            if str(exc) == "api_22":
                break
    entries = {}
    completed = set()
    prior_failures = []
    entries_file = checkpoint.with_name("entries.jsonl") if checkpoint else None
    if checkpoint and checkpoint.exists():
        try:
            saved = json.loads(checkpoint.read_text(encoding="utf-8"))
            completed = set(saved.get("completed_areas", []))
            if entries_file and entries_file.exists():
                for line in entries_file.read_text(encoding="utf-8").splitlines():
                    entry = Entry.model_validate_json(line)
                    entries[entry.source_id] = entry
            else:
                for item in saved.get("entries", []):
                    entry = Entry.model_validate(item)
                    entries[entry.source_id] = entry
        except (OSError, ValueError, TypeError, ValidationError):
            failures.append("checkpoint:invalid")
            completed = set()
    tried = Counter()
    for area, domain in areas.items():
        if any(item.endswith(":api_22") for item in failures):
            break
        if area in completed:
            continue
        if sample and tried[domain]:
            continue
        tried[domain] += 1
        prior_failures = [item for item in prior_failures if not item.startswith(f"{area}:")]
        try:
            batch, errors = collect_area(api, area, domain, area_names.get(area, domain))
            for entry in batch:
                entries[entry.source_id] = entry
            if entries_file and batch:
                with entries_file.open("a", encoding="utf-8") as stream:
                    stream.writelines(entry.model_dump_json() + "\n" for entry in batch)
            failures.extend(errors)
            if not errors:
                completed.add(area)
        except FetchError as exc:
            failures.append(f"{domain}:area_{area}:{exc}")
            if str(exc) in {"http_429", "api_22"}:
                break
        if checkpoint:
            checkpoint.write_text(json.dumps({"completed_areas": sorted(completed),
                "failures": [*prior_failures, *failures]}, ensure_ascii=False), encoding="utf-8")
        if progress:
            progress(len(completed), len(areas), area)
    failures = [*prior_failures, *failures]
    return list(entries.values()), failures


def run(*, sample=False, apply=False, resume: Path | None = None, category_codes=None):
    key = get_settings().easylaw_api_key.get_secret_value().strip()
    if not key:
        raise FetchError("missing_easylaw_api")
    root = (PROJECT_ROOT / "data" / "legal_work" / "easylaw").resolve()
    allowed = (PROJECT_ROOT / "data" / "legal_work").absolute()
    if not root.is_relative_to(allowed):
        raise FetchError("invalid_collection_path")
    destination = resume.resolve() if resume else root / uuid4().hex
    if not destination.is_relative_to(allowed):
        raise FetchError("invalid_collection_path")
    raw = destination / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    checkpoint = destination / "checkpoint.json"
    progress_log = destination / "progress.jsonl"
    def progress(done, total, area):
        with progress_log.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"completed_areas": done, "total_areas": total,
                                     "last_area": area}, ensure_ascii=False) + "\n")
    with httpx.Client(timeout=20, trust_env=False, follow_redirects=False) as client:
        api = Collector(client, key, raw)
        try:
            entries, failures = collect(api, sample=sample, checkpoint=checkpoint, progress=progress,
                                        category_codes=set(category_codes) if category_codes else None)
        except FetchError as exc:
            entries, failures = [], [str(exc)]
    counts = dict(Counter(entry.domain for entry in entries))
    export_name = "export_sample.json" if sample else ("export_stage2.json" if category_codes else "export_full.json")
    export = destination / export_name
    export.write_text(json.dumps([entry.model_dump() for entry in entries], ensure_ascii=False), encoding="utf-8")
    coverage = "sample" if sample or failures else ("category_subset" if category_codes else "full")
    report = {"coverage": coverage, "counts": counts,
              "requests": api.request_no, "failures": failures, "imported": False,
              "completed_areas": len(json.loads(checkpoint.read_text(encoding="utf-8")).get("completed_areas", []))
                  if checkpoint.exists() else 0}
    if apply and entries and not sample and not failures:
        # Partial snapshots never deactivate entries that might just be missing due to a failed request.
        complete = (frozenset(counts) if not sample and not failures and
                    (not category_codes or set(category_codes) == set(LEGACY_DOMAINS)) else frozenset())
        try:
            run_id, changed = import_export(export, complete_domains=complete)
            report.update(imported=True, ingest_run_id=run_id, changed_documents=changed)
        except Exception as exc:
            report["failures"].append(f"import:{type(exc).__name__}")
            report["coverage"] = "sample"
    report_name = "report_sample.json" if sample else ("report_stage2.json" if category_codes else "report_full.json")
    (destination / report_name).write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return destination, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sample", action="store_true")
    parser.add_argument("--resume", type=Path, help="Resume from a prior collection directory.")
    parser.add_argument("--category-code", action="append", help="Restrict collection to official top-level category codes.")
    parser.add_argument("--apply", action="store_true", help="Index the snapshot in the configured database.")
    args = parser.parse_args()
    try:
        path, report = run(sample=args.sample, apply=args.apply, resume=args.resume,
                           category_codes=args.category_code)
    except FetchError as exc:
        parser.exit(1, f"Collection failed: {exc}\n")
    print(path)
    print(json.dumps(report, ensure_ascii=False))
    if report["failures"]:
        parser.exit(2)


if __name__ == "__main__":
    main()

