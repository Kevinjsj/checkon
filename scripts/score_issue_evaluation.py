"""Score frozen issue-evaluation labels against scenario output."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path


def read_jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf8").splitlines() if line.strip()]


def key(row):
    return str(row["source_id"]),int(row["article_no"]),int(row.get("article_branch") or 0)


def fact_key(row):
    return (row["action_type"], "".join(row["object_text"].split()), row["polarity"])


def score(labels, outputs):
    by_id = {}
    for row in outputs:
        id_ = row["input_sha256"]
        if id_ in by_id:
            raise ValueError(f"Duplicate output ID: {id_}")
        by_id[id_] = row
    groups = defaultdict(Counter)
    known_ids = {label["input_sha256"] for label in labels}
    unknown = set(by_id) - known_ids
    if unknown:
        raise ValueError(f"Outputs contain {len(unknown)} unknown input IDs")
    for label in labels:
        counts = groups[label["domain"]]
        counts["scenarios"] += 1
        if label.get("category") == "normal":
            counts["normal"] += 1
        expected = {key(r) for r in label.get("expected_articles", [])}
        if not expected and label.get("source_id") and label.get("article_no"):
            expected.add(key(label))
        counts["expected"] += len(expected)
        expected_facts = {fact_key(item) for item in label.get("facts", [])}
        counts["facts_expected"] += len(expected_facts)
        result = by_id.get(label["input_sha256"])
        if result is None or result.get("responded") is not True:
            counts["no_response"] += 1
            continue
        if result.get("domain") is not None:
            counts["domain_evaluated"] += 1
            counts["domain_matched"] += result["domain"] == label["domain"]
        for name in ("citation_violations", "unsupported_numbers"):
            if type(result.get(name)) is not int or result[name] < 0:
                raise ValueError(f"Missing or invalid measured field: {name}")
            counts[name] += result[name]
        actual_facts = {fact_key(item) for item in result.get("facts", [])} if expected_facts else set()
        counts["facts_found"] += len(expected_facts & actual_facts)
        counts["facts_predicted"] += len(actual_facts)
        result_by_grade = defaultdict(set)
        for basis in result.get("bases", []):
            if basis.get("grade") in {"A", "B", "related_rule"} and basis.get("source_type")=="law":
                result_by_grade[basis["grade"]].add(key(basis))
        found=set().union(*result_by_grade.values())
        counts["found"] += len(found & expected)
        for grade in ("A","B","related_rule"):
            predicted=result_by_grade[grade]
            counts[grade+"_predicted"]+=len(predicted)
            counts[grade+"_matched"]+=len(predicted & expected)
        if label.get("category")=="normal":
            counts["normal_alert"]+=bool(result_by_grade["A"])
            counts["normal_any_alert"]+=any(result_by_grade.values())
    def ratio(n,d):
        return n/d if d else None
    return {domain:{**c,"recall":ratio(c["found"],c["expected"]),
                    "precision_A":ratio(c["A_matched"],c["A_predicted"]),
                    "fact_recall":ratio(c["facts_found"],c["facts_expected"]),
                    "fact_precision":ratio(c["facts_found"],c["facts_predicted"]),
                    "normal_alert_rate":ratio(c["normal_alert"],c["normal"]),
                    "normal_any_alert_rate":ratio(c["normal_any_alert"],c["normal"]),
                    "domain_accuracy":ratio(c["domain_matched"],c["domain_evaluated"])}
            for domain,c in sorted(groups.items())}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("labels",type=Path)
    p.add_argument("outputs",type=Path)
    p.add_argument("--manifest",type=Path,required=True)
    args=p.parse_args()
    manifest=json.loads(args.manifest.read_text(encoding="utf8"))
    digest=hashlib.sha256(args.labels.read_bytes()).hexdigest()
    if manifest["labels_sha256"] != digest:
        raise SystemExit("Frozen label hash mismatch")
    labels=read_jsonl(args.labels)
    if len({r["input_sha256"] for r in labels}) != len(labels):
        raise SystemExit("Duplicate label IDs")
    print(json.dumps(score(labels,read_jsonl(args.outputs)),ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
