# Research Workspace (`research/`)

모든 테스트, 평가 러너, 벤치마크·시나리오 검증 산출물을 보관·실행하는 리서치 전용 디렉터리입니다.

- `research/tests/`: Python 단위·통합 회귀 테스트(`pyproject.toml`의 `testpaths = ["research/tests"]`, `cache_dir = "research/.pytest_cache"`).
- `research/runners/`: S1~S29 종합 시나리오·Golden v2 평가·오프라인 준비 점검 실행기.
- `research/outputs/`: 테스트·시나리오·P0~P7 측정 JSON 산출물 저장소.
