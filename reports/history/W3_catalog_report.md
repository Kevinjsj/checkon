# W3 법령 후보 구축 기록

개발 DB 5433에서 조문 색인의 정상 키를 기준으로 의무·벌칙·기간·구제 단서가 있는 법령 후보 106,359건을 생성했습니다. 한 법령의 조·가지번호별로 대표 구간을 골랐습니다. 매핑이 없는 법령은 기타 영역으로 표시했습니다. 실행 ID는 `53bfb3b3-32d9-4b7b-85fd-5b42399dade9`입니다.

출처 정책, 인용 범위, 법령·조문 키를 모두 통과한 후보는 106,359건입니다. 이 결과는 구조 검증입니다. 사용자 승인 및 자동 검증 승격은 0건입니다. 신뢰 등급 B/T2 서비스 연결, T1 트리거, 생활법령·판례 출처 후보, 분리 검증 전체와 공개용 감사 도구는 미완료입니다.

재현 명령은 `python scripts/issue_dev_catalog_rules.py`와 `python scripts/issue_dev_check_catalog.py`입니다. 집계는 `SELECT status,count(*) FROM catalog_candidates WHERE extractor_version='w3-law-rules-v1' GROUP BY 1`로 확인했습니다.

활성 생활법령 8,337개 구간을 모델 초안 대기열에 등록했습니다. 실행 ID는 `c3317925-16ea-4e21-af22-7c4a7557fb3c`입니다. 이 대기열에는 모델이 작성한 문장이나 최종 검증 결과가 없습니다. 재현 명령은 `python scripts/issue_dev_queue_easylaw.py`입니다. 1차 쿼리는 취소했으며, 개선 쿼리는 활성 구간으로 먼저 좁힌 뒤 청크 ID로 조회합니다.

## 생활법령 초안 처리 및 판례 대기열

- `python scripts/issue_dev_process_easylaw.py --limit 4`에서 후보 4건 중 3건의 인용 위치가 원문과 일치했습니다. 1건은 실패로 기록했습니다. 별도 함의 검사에서 일치한 3건 중 2건은 지지, 1건은 거절이었습니다. 3건은 검토 상태이며 서비스 카드가 아닙니다. 모델 응답은 자유 텍스트로 적재하지 않고 검증된 문자 위치와 결과를 기록했습니다.
- `python scripts/issue_dev_queue_precedents.py --top-per-domain 20`으로 판례 연결 상위 조문과 판시사항 180쌍을 모델 초안 대기열에 등록했습니다. 실행 ID는 `eb06a6b4-aa39-4781-b62a-df162e8ace0a`입니다. 20은 이번 개발 실행의 영역별 상한입니다.

## 자동 승격 전 읽기 전용 감사

`scripts/issue_dev_w3_promotion_audit.py`를 개발 DB 5433에서 실행했습니다. 법령 규칙 후보 106,359건은 모두 `checked`이나, 이는 기존 V1 출처·인용 범위·조문 키의 구조 확인만 뜻합니다. `issue_catalog`에는 항목이 없고 검증기 `w3-calibration-v1`, `w3-calibration-v2`는 모두 `pending`입니다. 후보의 빈 영역 및 같은 주 근거 구간 중복은 0건이고 심각도 매핑 설정은 존재했습니다. 세부 집계는 `reports/W3_promotion_audit.json`에 보존했습니다.

지시서의 전역 조건은 보정을 통과해 활성화된 검증기 버전이 없으면 `auto_verified`를 부여하지 못하게 합니다. 또한 현재 배치에는 L1의 V3(서술 숫자·기한), V4(트리거), V5(영역), V6(금지 표현), V7(동일 주 근거 쟁점), V8(조치 근거) 전체 검사와 L3 충돌 검사, L4 고정 문형 확인이 구현되지 않았습니다. E1에는 L2 분리 검증이 면제되지만 이 결손은 그대로 남습니다. 따라서 자동 승격 스크립트를 실행하지 않았고 `approved` 또는 `auto_verified` 상태를 기록하지 않았습니다. 후보별 검증과 로그를 완성한 뒤 활성 검증기 조건을 재확인해야 합니다.
