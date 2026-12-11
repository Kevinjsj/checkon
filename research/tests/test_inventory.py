"""1. 인벤토리 해시·중복 판정 테스트 (임시 합성 폴더 사용)."""

import hashlib
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.inventory_legal_raw import classify, inspect, sha256_file


def test_classify_and_sha256():
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "prec" / "bodies" / "000123" / "123456.xml"
        p.parent.mkdir(parents=True, exist_ok=True)
        content = b"<PrecService><title>test</title></PrecService>"
        p.write_bytes(content)

        fmt = classify(Path("prec/bodies/000123/123456.xml"))
        assert fmt == "prec_xml"

        res = inspect((tmp, "prec/bodies/000123/123456.xml"))
        assert res["status"] == "ok"
        assert res["bytes"] == len(content)
        assert res["sha256"] == hashlib.sha256(content).hexdigest()


def test_html_title_and_body_empty():
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "prec" / "bodies" / "000625" / "625857.html"
        p.parent.mkdir(parents=True, exist_ok=True)
        # 625857처럼 iframe과 script만 있고 가시 텍스트가 없는 HTML
        html_content = b"<html><head><script>var x=1;</script></head><body><iframe src='about:blank'></iframe></body></html>"
        p.write_bytes(html_content)

        res = inspect((tmp, "prec/bodies/000625/625857.html"))
        assert res["status"] == "partial"
        assert res["reason"] == "html_title_and_body_empty"
