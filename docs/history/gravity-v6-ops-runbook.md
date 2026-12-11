# Gravity v6 운영 적용 절차

[지시서](gravity_ops_apply_instruction_v6.md)와 [최종 검증 보고서](final_verification_report.md)를 함께 읽는다.

1. 작업 시간을 확인한다. 기존 PostgreSQL 인스턴스의 운영 데이터 경로를 확인하고, API·워커·웹에 새 요청이 들어오지 않게 한다. 적용 스크립트의 기본 모드는 읽기 전용 사전점검이다.
2. Windows에서는 저장소 루트에서 `.venv/Scripts/python.exe scripts/ops_apply_v12.py`로 사전점검한다. 로컬 `paper_company`, PostgreSQL 15+, 현재 리비전, 저장공간, 수집 스냅샷 해시를 확인한다. PostgreSQL이 멈춰 있으면 이미 초기화된 기존 클러스터만 기동한다. 새 클러스터 초기화나 데이터 삭제는 하지 않는다.
3. 빌드와 서비스 정지 상태가 확인되면 아래 명령으로 실행한다. Windows 시작 스크립트는 점유 포트와 기존 워커를 확인하고, 임의의 기존 프로세스를 중지하지 않는다.

```powershell
.venv/Scripts/python.exe scripts/ops_apply_v12.py --apply --window-confirmed --restart-command powershell.exe -NoProfile -File scripts/start_ops_v12.ps1
```

Git Bash에서는 같은 인수를 `bash scripts/ops_apply_v12.sh`에 전달할 수 있다. Windows 외 배포의 경우 확인된 서비스 관리자 명령을 명시한다.

실행 시 적용 전 리비전 기록 → 커스텀 덤프 → `pg_restore --list` 및 덤프 SHA-256 → Alembic → 생활법령 적재 → 검증 쿼리 → 서비스 시작 → 스모크 순으로 진행한다. 현재 저장소의 JSON 적재기는 기본 명령이 쓰기 동작이므로 지시서 예시의 미지원 `--apply`를 적재기 인수로 넘기지 않는다. 운영 적용 플래그는 바깥 배포 스크립트에만 있다.

실패 시 다음 단계를 실행하지 않는다. `logs/ops/apply_*.log`의 마지막 단계, 백업 경로와 해시, 생활법령 적재 로그의 실행 UUID를 확인한다. 적용 전후 운영 스모크 자료가 없으면 적용 단계를 통과 처리하지 않는다.

## 복구

- 생활법령 단독 복구는 `python -m paper_company.ingest.easylaw --rollback-run <적재 UUID>`를 사용한다. 더 최근 적용이 같은 자료를 변경했다면 최근 실행을 먼저 검토한다.
- 시드 복구는 위 생활법령 복구와 서비스 정지 후 `alembic downgrade 20261127_v12_retention`을 사용한다. 후속 데이터가 시드를 참조하거나 값이 바뀌면 즉시 중단해 백업 복원 경로를 검토한다.
- 전체 복구는 정지 상태에서 검증된 백업을 별도 깨끗한 DB에 복원하고 데이터·서비스를 확인한 후 전환한다. 운영 DB를 바로 지우거나 검증 없이 덮어쓰지 않는다.

운영 시나리오·개체 사전 측정은 각각 [실행 기록](scenario_results_full.md), [측정 절차](entity_dict_effect.md)를 참고한다. 자동 승인에는 운영 작업 외의 정량 및 회귀 증거도 필요하다.

