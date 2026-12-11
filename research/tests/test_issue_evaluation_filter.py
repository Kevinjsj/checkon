import importlib.util
from pathlib import Path
import sys


SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(SCRIPTS))
SPEC = importlib.util.spec_from_file_location("issue_generate", SCRIPTS / "generate_issue_evaluation.py")
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)


def test_synthetic_filter_rejects_truncation_and_law_copy():
    article = "사업자가 물건을 수령한 뒤 필요한 절차를 이행하여야 한다."
    valid = "저는 인터넷에서 옷을 샀고 어제 배송받았습니다. 오늘 판매자에게 구매를 취소하고 싶다고 연락했습니다."
    assert module.eligible(valid, article)
    assert not module.eligible("..." + valid, article)
    assert not module.eligible(valid + " 제17조에 따라야 한다.", article)
    assert not module.eligible("김씨는 " + valid[3:], article)
