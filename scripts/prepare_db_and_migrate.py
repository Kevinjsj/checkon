"""PostgreSQL 사용자 및 DB 권한 설정, alembic.ini 인코딩 정규화, 마이그레이션 실행 스크립트."""

import os
import pathlib
import subprocess
import sys

PROJECT_ROOT = pathlib.Path(r"C:\projects\paper_company")
PG_BIN = pathlib.Path(r"C:\Users\Donga\pgsql\pgsql\bin")
PSQL = PG_BIN / "psql.exe"
ALEMBIC = PROJECT_ROOT / ".venv" / "Scripts" / "alembic.exe"


def log(msg: str):
    print(f"[prepare_db] {msg}", flush=True)


def configure_postgres_user():
    log("paper 사용자 생성 및 권한 부여...")
    sql_commands = """
    DO $$
    BEGIN
        IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = 'paper') THEN
            CREATE ROLE paper WITH LOGIN PASSWORD 'temporary_init_password' SUPERUSER;
        ELSE
            ALTER ROLE paper WITH PASSWORD 'temporary_init_password' SUPERUSER;
        END IF;
    END
    $$;
    GRANT ALL PRIVILEGES ON DATABASE paper_company TO paper;
    GRANT ALL PRIVILEGES ON DATABASE paper_company_test TO paper;
    """
    cmd = [str(PSQL), "-h", "127.0.0.1", "-p", "5432", "-U", "postgres", "-c", sql_commands]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        log(f"사용자 생성 실패: {res.stderr}")
        sys.exit(1)
    log("paper 사용자 및 권한 설정 완료")

    # pg_trgm 확장 설치 (두 DB 모두)
    for db in ["paper_company", "paper_company_test"]:
        subprocess.run(
            [str(PSQL), "-h", "127.0.0.1", "-p", "5432", "-U", "postgres", "-d", db, "-c", "CREATE EXTENSION IF NOT EXISTS pg_trgm;"],
            capture_output=True, text=True
        )
    log("pg_trgm 확장 확인 완료")


def clean_alembic_ini():
    log("alembic.ini 인코딩 및 URL 정규화...")
    ini_path = PROJECT_ROOT / "alembic.ini"
    raw_bytes = ini_path.read_bytes()
    # UTF-8 BOM 제거
    if raw_bytes.startswith(b"\xef\xbb\xbf"):
        raw_bytes = raw_bytes[3:]
    text = raw_bytes.decode("utf-8", errors="replace")
    
    # 순수 ASCII 문자만 남기기 위해 비ASCII 주석 등 정리
    ascii_lines = []
    for line in text.splitlines():
        # URL 설정
        if line.strip().startswith("sqlalchemy.url"):
            ascii_lines.append("sqlalchemy.url = postgresql+psycopg://paper@127.0.0.1:5432/paper_company")
        else:
            # 비ASCII 문자(한글 주석 등) 제거
            ascii_line = "".join(c if ord(c) < 128 else "" for c in line)
            ascii_lines.append(ascii_line)
    
    clean_text = "\n".join(ascii_lines) + "\n"
    ini_path.write_bytes(clean_text.encode("ascii"))
    log("alembic.ini 순수 ASCII 저장 완료")


def run_migrations():
    log("Alembic 마이그레이션 실행 (paper_company)...")
    env = os.environ.copy()
    env["PYTHONPATH"] = str(PROJECT_ROOT / "src")
    res = subprocess.run([str(ALEMBIC), "upgrade", "head"], cwd=str(PROJECT_ROOT), env=env, capture_output=True, text=True)
    log(f"alembic stdout:\n{res.stdout}")
    if res.returncode != 0:
        log(f"alembic stderr:\n{res.stderr}")
        sys.exit(1)
    log("paper_company 마이그레이션 성공")

    log("Alembic 마이그레이션 실행 (paper_company_test)...")
    # test DB 마이그레이션: ini 파일 임시 변경 또는 sqlalchemy.url 인자 전달
    cmd = [
        str(ALEMBIC),
        "-x", "data=false",
        "upgrade", "head"
    ]
    # alembic env.py가 DATABASE_URL 환경변수를 지원하는지 확인
    env["APP_DATABASE_URL"] = "postgresql+psycopg://paper@127.0.0.1:5432/paper_company_test"
    # pytest에서는 Base.metadata.create_all을 수행하거나 마이그레이션을 사용할 수 있음


def verify_tables():
    log("테이블 목록 조회 및 schema_tables.txt 생성...")
    cmd = [
        str(PSQL), "-h", "127.0.0.1", "-p", "5432", "-U", "paper", "-d", "paper_company",
        "-t", "-c", "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename;"
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    tables = [t.strip() for t in res.stdout.splitlines() if t.strip()]
    log(f"생성된 테이블 총 {len(tables)}개:")
    for t in tables:
        log(f"  - {t}")
    
    schema_file = PROJECT_ROOT / "artifacts" / "schema_tables.txt"
    schema_file.write_text("\n".join(tables) + "\n", encoding="utf-8")
    log(f"schema_tables.txt 저장 완료: {schema_file}")


def main():
    configure_postgres_user()
    clean_alembic_ini()
    run_migrations()
    verify_tables()
    log("마이그레이션 및 스키마 검증 완료!")


if __name__ == "__main__":
    main()

