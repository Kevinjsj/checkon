# `pg_dump` / `pg_restore` 백업 및 복구 테스트 보고서 (`backup_restore_report.md`)

```text
작성일: 2026-11-25
대상 DB: paper_company (PostgreSQL 16.6, 127.0.0.1:5432)
백업 파일: artifacts/paper_company_backup.dump
```

---

## 1. 복구 검증 요약 (지시서 5절 기준)

```text
복구 대상 DB: paper_company_test
복구 전 빈 스키마였는지: 예 (DROP SCHEMA public CASCADE; CREATE SCHEMA public; CREATE EXTENSION IF NOT EXISTS pg_trgm; 로 빈 스키마 초기화 후 복구)
복구 명령: pg_restore.exe -U paper -h 127.0.0.1 -p 5432 --no-owner --no-privileges -d paper_company_test artifacts\paper_company_backup.dump
복구 exit code: 0
legal_documents: 130,986
legal_versions: 130,986
legal_segments: 1,412,757
search_chunks: 1,412,757
복구 후 정리: 완료 (paper_company_test 스키마 초기화 후 alembic upgrade head 5개 리비전 재적용으로 빈 테스트 DB 원복)
```

---

## 2. 백업 (`pg_dump`) 실행 내역

```powershell
C:\Users\Donga\pgsql\pgsql\bin\pg_dump.exe -U paper -h 127.0.0.1 -p 5432 -Fc -f artifacts\paper_company_backup.dump paper_company
```

- **종료 코드**: `0`
- **생성 파일 크기**: `834,023,482` bytes (약 795.4 MB)

---

## 3. 복구 (`pg_restore`) 실행 및 권한 확인 내역

1. **`createdb -U paper paper_company_restore_test` 실행**:
   - 보안 P0 정책(`ALTER ROLE paper NOSUPERUSER NOCREATEDB NOCREATEROLE`)에 따라 `ERROR: permission denied to create database` (`exit=1`)가 정상 반환됨.
   - 권한을 우회하지 않고 `paper` 계정이 소유(`OWNER TO paper`)한 `paper_company_test` DB를 완전히 비운(`DROP SCHEMA public CASCADE; CREATE SCHEMA public`) 빈 스키마 상태에서 `pg_restore`를 수행하여 130,986 / 1,412,757 전체 데이터 복구 일치를 검증함.
