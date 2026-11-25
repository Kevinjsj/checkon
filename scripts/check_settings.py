import sys
from pathlib import Path

from pydantic import ValidationError


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from paper_company.settings import ENV_FILE, PROJECT_ROOT, get_settings


def main() -> int:
    if not ENV_FILE.is_file():
        print(f"[FAIL] 프로젝트 .env가 없습니다: {ENV_FILE}")
        return 1

    try:
        settings = get_settings()
    except ValidationError as exc:
        print("[FAIL] 설정 형식이 올바르지 않습니다.")

        for error in exc.errors(include_input=False, include_url=False):
            location = ".".join(str(part) for part in error["loc"])
            print(f"- {location}: {error['msg']}")

        return 1
    except Exception as exc:
        print(f"[FAIL] 설정 로딩 실패: {type(exc).__name__}")
        print("환경 변수 형식과 CORS JSON 배열 형식을 확인하세요.")
        return 1

    print("[OK] 설정 로딩 성공")
    print(f"프로젝트 루트: {PROJECT_ROOT}")
    print(f"설정 파일: {ENV_FILE}")
    print(f"실행 환경: {settings.env}")
    print(f"백엔드 주소: {settings.host}:{settings.port}")
    print(f"기본 모델: {settings.ai_default_provider}")
    print(f"원본 폴더: {settings.legal_raw_dir}")
    print(f"원본 폴더 존재: {settings.legal_raw_dir.is_dir()}")

    configured = {
        "법률 수집 API 설정": bool(
            settings.law_api_oc.get_secret_value().strip()
        ),
        "DB 접속 정보": bool(
            settings.database_url.get_secret_value().strip()
        ),
    }

    for label, present in configured.items():
        status = "입력됨" if present else "미입력"
        print(f"{label}: {status}")

    for provider in ("gemini", "qwen"):
        errors = settings.provider_config_errors(provider)

        if errors:
            print(f"{provider}: 설정 미완료")
            for error in errors:
                print(f"  - {error}")
        else:
            print(f"{provider}: 필수 값 입력됨 · 연결 미검증")

    print("외부 API 호출 및 DB 접속은 수행하지 않았습니다.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())