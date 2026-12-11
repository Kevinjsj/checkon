# Gravity v7 운영 반영 상태

2026-11-26 · 사용자가 “기동시점은 지금”으로 운영 적용을 승인했다. 기존 PostgreSQL을 기동하고 백업 후 최신 head와 생활법령을 적용했다. API·워커·웹은 기동 상태다. 운영 검증 20개와 초기 스모크 3개가 통과했다. 나머지 운영 시나리오 결과에 따라 전체 승인 판정을 갱신한다.

운영 백업은 `backups/pre_v12_easylaw_20261126_204425_276454.dump`이며 SHA-256은 `75D15785E42F9F7074CD5FDA164B5287E7044E0C41FCF6F8B7DFDE06C32BF0EB`이다. 적용 전 리비전은 `20261125_stage5_finalization`, 적용 후는 `20261128_v12_easylaw_runs`다. 초기 명령은 성공 메시지의 Windows 문자 인코딩 오류로 실패 종료됐다. DB 및 스모크 JSON은 통과 상태로 저장됐고 하위 명령 UTF-8 출력을 보완했다.

## 지시서 반영

| 범위 | 반영 |
|---|---|
| A 운영 적용 | [v6 운영 스크립트](../scripts/ops_apply_v12.py)를 재사용한다. 운영 작업 시간 확정 후 기존 PostgreSQL을 기동하고, 현재 리비전과 디스크를 확인한 뒤 백업부터 진행한다. JSON 적재기는 배포 스크립트에서 호출하며 별도 `--apply`를 받지 않는다. |
| B 시나리오 | [실행 도구](../scripts/verify_v6_scenarios.py)에 S3·S6과 선택 입력 S8·S14를 추가했다. S8은 이미 등록된 유형·문서로 실행하며 운영 DB에 임시 시드를 삽입하지 않는다. S14는 승인된 비식별 한국어 PNG/JPEG 샘플을 업로드해 실제 워커 완료와 OCR 안내를 확인한다. 샘플 없이 S14를 통과 처리하지 않는다. S11 운영 배치, S12 운영 차단 및 브라우저 체크는 별도 증거를 첨부한다. |
| C 개체 사전 | 제공받은 비식별 질문 30건의 기대 자료 패턴을 실제 적재 ID로 치환했다. 운영 검색 적중률은 60.0%에서 93.3%로 높아졌다. [측정 기록](entity_dict_effect.md) |
| D 운영 지표 | [수집 확인 도구](../scripts/collect_ops_v7_metrics.py)는 운영 DB를 읽기 전용으로 조회한다. 다섯 뷰, 유형 예측 건수, 유형 정정 건수, S5 시간 쌍, 역할 변경 이벤트와 가중 폴백률·재시도율을 출력한다. 질문 텍스트나 세션 ID는 내보내지 않는다. |
| E 판정 | `--policy v7`에서는 유형 정확도·역할 변경 시간·폴백률의 수집 개시 증거를 판정한다. 패턴 튜닝 실측은 별도 회전 조건을 승인 기록에 남긴다. 개체 사전만 남다면 `withheld_corpus_pending`이고, 그 외 미달이 있으면 `withheld`다. 모두 통과해야 승인 시각을 기록한다. |

## 운영 증거 생성 순서

1. 작업 시간을 확인하고 [운영 적용 절차](gravity-v6-ops-runbook.md)를 따른다. 요청 경로, 대기 작업, 백업 무결성과 적재 수량을 확인한다.
2. `python scripts/verify_v6_scenarios.py --json logs/ops/scenarios.json`을 실행한다. S8은 `--s8-type`과 `--s8-document`를 같이 지정한다. S14는 `--ocr-sample`로 비식별 스캔을 제공한다. 로컬 Tesseract의 `kor` 언어 데이터도 필요하다.
3. API에서 보이지 않는 S2 이전 답변 접기, S5 관점 변경, S7 소제목 대칭, S13 라벨과 링크 클릭을 운영 웹에서 확인한다. S13의 실제 모델과 인용 게이트, S11 배치, S12 차단 결과의 증거를 별도로 기록한다.
4. `python scripts/collect_ops_v7_metrics.py logs/ops/scenarios.json --json logs/ops/metrics-v7.json`을 실행한다. 유형 정확도는 별도로 확인한 정답 유형과 예측 유형을 비교한다. 정정 이벤트는 검토 대상을 찾는 데 사용한다. 역할 변경 시간은 같은 S5 문서의 최초 분석과 관점 변경을 짝지어 비교한다. 폴백률은 일별 턴 수로 가중 집계한다.
5. 말뭉치를 받으면 [개체 사전 절차](entity_dict_effect.md)로 적중률을 측정한다. 증거 목록을 갱신한 뒤 `python scripts/evaluate_v6_acceptance.py artifacts/gravity-v7-acceptance-evidence.json --policy v7 --decision artifacts/gravity-v7-decision.json`을 실행한다. D의 세 항목에는 실제 운영 지표 JSON을 연결한다.

운영 배포 후 수정 사항과 최신 검증 범위는 [최종 검증 보고서](final_verification_report.md)에 기록했다. 한국어 OCR 스캔은 다음 회차에 검증한다. 운영 웹은 별도 빌드 디렉터리에서 교체했고 기본 경로의 웹 빌드도 갱신했다. 이후 전체 재기동에는 기존 시작 절차를 사용한다.

현재 [판정 JSON](../artifacts/gravity-v7-decision.json)은 `withheld`다. 남은 필수 증거는 S14 한국어 OCR 스캔이다.
