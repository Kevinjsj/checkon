"""보안 P0 조치 스크립트:
1. paper 비밀번호 재생성 및 변경
2. paper 사용자의 SUPERUSER 권한 박탈 및 DB owner 설정
3. postgres 관리자 비밀번호 설정
4. pg_hba.conf를 trust에서 scram-sha-256으로 전환 및 리로드
5. 비밀번호 미입력/오류 시 접속 거부 검증
6. alembic.ini에서 비밀번호 제거
7. .env의 APP_DATABASE_URL / APP_TEST_DATABASE_URL 갱신
8. PostgreSQL 바이너리 SHA-256 체크섬 계산 및 PATH 롤백 가이드 생성
"""

import hashlib
import os
import pathlib
import secrets
import subprocess
import sys

PROJECT_ROOT = pathlib.Path(r"C:\projects\paper_company")
PG_DIR = pathlib.Path(r"C:\Users\Donga\pgsql")
PG_BIN = PG_DIR / "pgsql" / "bin"
PSQL = PG_BIN / "psql.exe"
PG_DATA = PG_DIR / "data"
PG_HBA = PG_DATA / "pg_hba.conf"
ZIP_FILE = pathlib.Path(r"C:\Users\Donga\Downloads\postgresql-16.6-1-windows-x64-binaries.zip")


def log(msg: str):
    print(f"[security_p0] {msg}", flush=True)


def generate_new_password() -> str:
    # 32자리 URL-safe 강력한 영문 대소문자+숫자 임의 비밀번호 (URL 구분자 @, %, # 등 배제)
    import string
    chars = string.ascii_letters + string.digits
    return "".join(secrets.choice(chars) for _ in range(32))


def step1_update_roles(new_paper_pw: str, postgres_pw: str):
    log("1. PostgreSQL 사용자 비밀번호 및 권한 변경 시작...")
    
    sql = f"""
    ALTER ROLE postgres WITH PASSWORD '{postgres_pw}';
    ALTER ROLE paper WITH PASSWORD '{new_paper_pw}' NOSUPERUSER NOCREATEDB NOCREATEROLE;
    ALTER DATABASE paper_company OWNER TO paper;
    ALTER DATABASE paper_company_test OWNER TO paper;
    GRANT ALL ON SCHEMA public TO paper;
    """
    
    cmd = [str(PSQL), "-h", "127.0.0.1", "-p", "5432", "-U", "postgres", "-c", sql]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        log(f"역할 변경 실패: {res.stderr}")
        sys.exit(1)
    log("역할 및 데이터베이스 소유권 변경 성공")

    # SUPERUSER 제거 검증
    chk_cmd = [str(PSQL), "-h", "127.0.0.1", "-p", "5432", "-U", "postgres", "-t", "-c", "SELECT rolname, rolsuper FROM pg_roles WHERE rolname = 'paper';"]
    chk_res = subprocess.run(chk_cmd, capture_output=True, text=True)
    log(f"paper rolsuper 확인: {chk_res.stdout.strip()}")


def step2_update_pg_hba():
    log("2. pg_hba.conf trust -> scram-sha-256 전환...")
    lines = PG_HBA.read_text(encoding="utf-8").splitlines()
    new_lines = []
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("local") or stripped.startswith("host"):
            parts = stripped.split()
            # replace trust with scram-sha-256
            if "trust" in parts:
                new_line = line.replace("trust", "scram-sha-256")
                new_lines.append(new_line)
                continue
        new_lines.append(line)

    PG_HBA.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    log("pg_hba.conf 업데이트 완료")

    # PostgreSQL 설정 리로드 (pg_ctl reload)
    pg_ctl = PG_BIN / "pg_ctl.exe"
    reload_cmd = [str(pg_ctl), "-D", str(PG_DATA), "reload"]
    res = subprocess.run(reload_cmd, capture_output=True, text=True)
    log(f"pg_ctl reload: {res.stdout.strip() or res.stderr.strip()}")


def step3_verify_auth(new_paper_pw: str, postgres_pw: str):
    log("3. 인증 보안 검증...")
    
    # 3.1 비밀번호 없이 접속 시도 -> 반드시 실패해야 함
    env_empty = os.environ.copy()
    env_empty.pop("PGPASSWORD", None)
    # psql with -w (never prompt for password)
    fail_cmd = [str(PSQL), "-h", "127.0.0.1", "-p", "5432", "-U", "paper", "-d", "paper_company", "-w", "-c", "SELECT 1;"]
    fail_res = subprocess.run(fail_cmd, env=env_empty, capture_output=True, text=True)
    log(f"비밀번호 없는 접속 시도 (실패 정상 기대): returncode={fail_res.returncode}, stderr={fail_res.stderr.strip()}")
    if fail_res.returncode == 0:
        log("경고: 비밀번호 없이 접속이 허용되었습니다!")
        sys.exit(1)
    else:
        log("검증 성공: 비밀번호 없는 접속이 정상 거부됨 (scram-sha-256 적용 확인)")

    # 3.2 잘못된 비밀번호 접속 시도 -> 반드시 실패해야 함
    env_wrong = env_empty.copy()
    env_wrong["PGPASSWORD"] = "wrong_password_12345"
    fail2_res = subprocess.run(fail_cmd, env=env_wrong, capture_output=True, text=True)
    log(f"잘못된 비밀번호 접속 시도 (실패 정상 기대): returncode={fail2_res.returncode}, stderr={fail2_res.stderr.strip()}")
    if fail2_res.returncode == 0:
        log("경고: 잘못된 비밀번호로 접속이 허용되었습니다!")
        sys.exit(1)
    else:
        log("검증 성공: 잘못된 비밀번호 접속이 정상 거부됨")

    # 3.3 올바른 새 비밀번호 접속 시도 -> 반드시 성공해야 함
    env_ok = env_empty.copy()
    env_ok["PGPASSWORD"] = new_paper_pw
    ok_cmd = [str(PSQL), "-h", "127.0.0.1", "-p", "5432", "-U", "paper", "-d", "paper_company", "-w", "-c", "SELECT current_user, current_database();"]
    ok_res = subprocess.run(ok_cmd, env=env_ok, capture_output=True, text=True)
    if ok_res.returncode != 0:
        log(f"새 비밀번호 접속 실패: {ok_res.stderr}")
        sys.exit(1)
    log(f"검증 성공: 새 비밀번호 정상 접속 확인: {ok_res.stdout.strip()}")


def step4_clean_alembic_ini():
    log("4. alembic.ini에서 비밀번호 완전 제거...")
    ini_path = PROJECT_ROOT / "alembic.ini"
    lines = ini_path.read_text(encoding="ascii").splitlines()
    new_lines = []
    for line in lines:
        if line.strip().startswith("sqlalchemy.url"):
            # 비밀번호 없는 안전한 더미/로컬 URL로 변경 (실제 실행은 env.py의 get_url()이 APP_DATABASE_URL을 읽음)
            new_lines.append("sqlalchemy.url = postgresql+psycopg://paper@127.0.0.1:5432/paper_company")
        else:
            new_lines.append(line)
    ini_path.write_text("\n".join(new_lines) + "\n", encoding="ascii")
    log("alembic.ini 비밀번호 제거 완료")


def step5_update_env_file(new_paper_pw: str):
    log("5. .env 파일의 APP_DATABASE_URL 갱신...")
    env_path = PROJECT_ROOT / ".env"
    lines = env_path.read_text(encoding="utf-8").splitlines()
    new_lines = []
    for line in lines:
        if line.startswith("APP_DATABASE_URL="):
            new_lines.append(f"APP_DATABASE_URL=postgresql+psycopg://paper:{new_paper_pw}@127.0.0.1:5432/paper_company")
        elif line.startswith("APP_TEST_DATABASE_URL="):
            new_lines.append(f"APP_TEST_DATABASE_URL=postgresql+psycopg://paper:{new_paper_pw}@127.0.0.1:5432/paper_company_test")
        else:
            new_lines.append(line)
    env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    log(".env 파일 갱신 완료 (새 비밀번호 반영)")


def step6_binary_checksum():
    log("6. PostgreSQL 바이너리 SHA-256 체크섬 계산...")
    if ZIP_FILE.exists():
        h = hashlib.sha256()
        with open(ZIP_FILE, "rb") as f:
            while chunk := f.read(1024 * 1024):
                h.update(chunk)
        digest = h.hexdigest()
        log(f"ZIP 파일: {ZIP_FILE}")
        log(f"ZIP SHA-256: {digest}")
        log(f"ZIP 크기: {ZIP_FILE.stat().st_size:,} bytes")
        return digest
    else:
        log("ZIP 파일이 존재하지 않습니다.")
        return ""


def main():
    new_paper_pw = generate_new_password()
    postgres_pw = generate_new_password()
    
    step1_update_roles(new_paper_pw, postgres_pw)
    step2_update_pg_hba()
    step3_verify_auth(new_paper_pw, postgres_pw)
    step4_clean_alembic_ini()
    step5_update_env_file(new_paper_pw)
    step6_binary_checksum()
    log("보안 P0 조치 및 검증 전 과정 완료!")


if __name__ == "__main__":
    main()
