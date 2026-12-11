"""Build draft synthetic cases from frozen law segments, without catalog access."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import re

import httpx
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from issue_dev_db import ROOT, ROLE
from checkon.db import database_url
from checkon.issue_discovery.facts import mask

OUT = Path("golden/draft")
MODEL = "qwen2.5:14b"
QUERY = """
WITH ranked AS (
 SELECT m.domain_code,d.source_id,a.article_no,a.article_branch,a.segment_id,s.text,
 row_number() OVER (PARTITION BY m.domain_code ORDER BY md5(a.segment_id::text)) AS pos
 FROM domain_mappings m JOIN legal_documents d ON d.title=m.key_text AND d.source_type='law'
 JOIN law_article_index a ON a.law_document_id=d.id AND a.parser_version='w2-article-v1'
 JOIN legal_segments s ON s.id=a.segment_id
 WHERE m.map_kind='law_title' AND a.index_status='ok' AND a.unit_kind='article'
 AND length(s.text) BETWEEN 45 AND 850
)
SELECT domain_code,source_id,article_no,article_branch,segment_id,text
FROM ranked WHERE pos<=:per_domain ORDER BY pos,domain_code
"""


def grams(value):
    chars=re.sub(r"\s+","",value)
    return {chars[i:i+6] for i in range(max(0,len(chars)-5))}


def eligible(value, excerpt):
    if not 45<=len(value)<=550 or mask(value)!=value:
        return False
    if (value.lstrip().startswith(("...", "…")) or "..." in value or "\ufffd" in value
            or not re.search(r"(?:^|[\s.!?])(?:저는|제가|나는|내가|우리|제|내)\b", value)
            or re.search(r"제\s*\d+\s*조|별표\s*\d+|판결|법원은|법률에\s*따라", value)
            or re.search(r"[가-힣]씨는|해야\s*한다|하여야\s*한다", value)):
        return False
    generated=grams(value)
    return bool(generated) and len(generated & grams(excerpt))/len(generated)<=0.25


def main():
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--per-domain",type=int,default=20)
    args=parser.parse_args()
    url=make_url(database_url()).set(host="127.0.0.1",port=5433,username=ROLE,
        password=(ROOT/"dev.password").read_text(encoding="ascii").strip())
    engine=create_engine(url,hide_parameters=True)
    with engine.connect() as c:
        c.execute(text("SET TRANSACTION READ ONLY"))
        rows=c.execute(text(QUERY),{"per_domain":args.per_domain}).all()
    if not rows:
        raise SystemExit("No law evidence rows")
    OUT.mkdir(parents=True,exist_ok=True)
    path=OUT/"synthetic.jsonl"
    saved=[json.loads(line) for line in path.read_text(encoding="utf8").splitlines()] if path.exists() else []
    done={row["segment_id"] for row in saved}
    hashes={row["input_sha256"] for row in saved}
    counts=Counter()
    with httpx.Client(base_url="http://127.0.0.1:11434",trust_env=False,timeout=120) as client:
        for domain,source,article,branch,segment,excerpt in rows:
            if segment in done:
                continue
            prompt=("다음 조문을 검증할 수 있는 가상의 일상 상황을 전체 문장 2~4개로 한국어로 작성하세요. "
                    "1인칭으로 서술하고 조문 문구를 베끼거나 법률 결론을 쓰지 마세요. 실명, 연락처, "
                    '식별번호를 쓰지 마세요. {"input":"..."} JSON만 답하세요.\n조문:\n'+excerpt)
            reply=client.post("/api/generate",json={"model":MODEL,"prompt":prompt,"format":"json",
                "stream":False,"options":{"temperature":0,"num_predict":240}})
            reply.raise_for_status()
            try:
                value=json.loads(reply.json()["response"])["input"]
            except (ValueError,KeyError,TypeError):
                counts["invalid JSON"]+=1
                continue
            if not isinstance(value,str) or not eligible(value,excerpt):
                counts["filter rejection"]+=1
                continue
            hashed=hashlib.sha256(value.encode()).hexdigest()
            if hashed in hashes:
                counts["duplicate"]+=1
                continue
            row={"input":value,"input_sha256":hashed,"segment_id":segment,"source_id":source,
                 "article_no":article,"article_branch":branch,"domain":domain,"origin":"synthetic",
                 "category":"seed" if domain in {"labor","real_estate","finance"} else "expanded",
                 "input_type":"text","label_status":"draft"}
            with path.open("a",encoding="utf8") as stream:
                stream.write(json.dumps(row,ensure_ascii=False)+"\n")
            done.add(segment)
            hashes.add(hashed)
            counts["accepted"]+=1
            print("accepted",domain,counts["accepted"],flush=True)
    print(dict(counts),flush=True)


if __name__=="__main__":
    main()
