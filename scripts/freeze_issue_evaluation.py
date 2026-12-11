"""Freeze a complete synthetic evaluation corpus without overwriting a prior version."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path


def digest(data):
    return hashlib.sha256(data).hexdigest()


def freeze(source, target):
    labels = [json.loads(line) for line in source.read_text(encoding="utf8").splitlines() if line.strip()]
    if not labels:
        raise ValueError("The corpus is empty")
    if any(r.get("label_status")!="checked" for r in labels):
        raise ValueError("Labels require a recorded rule-based or human check")
    by_id = {r["input_sha256"] for r in labels}
    if len(by_id)!=len(labels) or any(digest(r["input"].encode())!=r["input_sha256"] for r in labels):
        raise ValueError("Input hashes are invalid or duplicated")
    for row in labels:
        if row.get("origin") != "synthetic" or row.get("category") not in {"seed", "expanded", "normal", "ambiguous"}:
            raise ValueError("Unknown origin or scenario category")
        if row["category"] in {"seed", "expanded"} and not (row.get("source_id") and row.get("article_no")):
            raise ValueError("Issue scenario has no exact law article")
        if row["category"] in {"normal", "ambiguous"} and (row.get("expected_articles") or row.get("article_no")):
            raise ValueError("Control scenario contains an issue target")
        for fact in row.get("facts", []):
            if (not isinstance(fact, dict) or not all(isinstance(fact.get(key), str) and fact[key]
                    for key in ("action_type", "object_text", "polarity")) or
                    fact["object_text"] not in row["input"] or
                    fact["polarity"] not in {"affirmed", "negated", "hypothetical", "asked"}):
                raise ValueError("Fact label does not match its input")
    categories = Counter(r["category"] for r in labels)
    if not {"seed","expanded","normal","ambiguous"}<=categories.keys():
        raise ValueError("Required W9 scenario categories are incomplete")
    data = source.read_bytes()
    manifest = {"version":target.name,"labels_sha256":digest(data),"count":len(labels),
                "categories":dict(categories),"fact_label_count":sum(bool(r.get("facts")) for r in labels),
                "frozen_at":datetime.now(timezone.utc).isoformat()}
    target.mkdir(parents=True,exist_ok=False)
    (target/"labels.jsonl").write_bytes(data)
    (target/"golden_freeze.json").write_text(json.dumps(manifest,indent=2)+"\n",encoding="utf8")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source",type=Path)
    parser.add_argument("target",type=Path)
    args=parser.parse_args()
    freeze(args.source,args.target)
