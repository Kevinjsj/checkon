"""로컬 PostgreSQL 16 다운로드, 무설치 포터블 설정 및 실행 스크립트."""

import os
import pathlib
import subprocess
import sys
import time
import urllib.request
import winreg
import zipfile

ZIP_URL = "https://get.enterprisedb.com/postgresql/postgresql-16.6-1-windows-x64-binaries.zip"
DOWNLOAD_DIR = pathlib.Path(r"C:\Users\Donga\Downloads")
ZIP_FILE = DOWNLOAD_DIR / "postgresql-16.6-1-windows-x64-binaries.zip"
TARGET_DIR = pathlib.Path(r"C:\Users\Donga\pgsql")
DATA_DIR = TARGET_DIR / "data"
LOG_FILE = TARGET_DIR / "postgresql.log"


def log(msg: str):
    print(f"[setup_postgres] {msg}", flush=True)


def download_zip():
    if ZIP_FILE.exists() and ZIP_FILE.stat().st_size > 300_000_000:
        log(f"이미 다운로드된 zip 파일이 존재합니다: {ZIP_FILE} ({ZIP_FILE.stat().st_size:,} bytes)")
        return
    log(f"PostgreSQL 16.6 바이너리 다운로드 시작: {ZIP_URL}")
    DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
    
    def reporthook(blocknum, blocksize, totalsize):
        if totalsize > 0:
            percent = blocknum * blocksize / totalsize * 100
            if int(percent) % 20 == 0 and (blocknum * blocksize) % (10 * 1024 * 1024) < blocksize:
                log(f"다운로드 진행 중: {percent:.1f}% ({blocknum * blocksize:,} / {totalsize:,} bytes)")

    urllib.request.urlretrieve(ZIP_URL, ZIP_FILE, reporthook)
    log(f"다운로드 완료: {ZIP_FILE} ({ZIP_FILE.stat().st_size:,} bytes)")


def extract_zip() -> pathlib.Path:
    TARGET_DIR.mkdir(parents=True, exist_ok=True)
    # Check if bin exists
    possible_bins = [
        TARGET_DIR / "pgsql" / "bin",
        TARGET_DIR / "bin",
    ]
    for b in possible_bins:
        if (b / "initdb.exe").exists():
            log(f"이미 추출된 바이너리가 존재합니다: {b}")
            return b

    log(f"압축 해제 시작: {ZIP_FILE} -> {TARGET_DIR}")
    with zipfile.ZipFile(ZIP_FILE, "r") as zf:
        zf.extractall(TARGET_DIR)
    log("압축 해제 완료")

    for b in possible_bins:
        if (b / "initdb.exe").exists():
            return b
    raise RuntimeError(f"initdb.exe를 찾을 수 없습니다: {TARGET_DIR}")


def init_db(bin_dir: pathlib.Path):
    if (DATA_DIR / "PG_VERSION").exists():
        log(f"데이터 디렉터리가 이미 초기화되어 있습니다: {DATA_DIR}")
        return
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    initdb = bin_dir / "initdb.exe"
    cmd = [
        str(initdb),
        "-D", str(DATA_DIR),
        "-U", "postgres",
        "-E", "UTF8",
        "--locale=C",
        "-A", "trust",
    ]
    log(f"initdb 실행: {' '.join(cmd)}")
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        log(f"initdb 실패: {res.stderr}")
        sys.exit(1)
    log("initdb 성공")


def start_postgres(bin_dir: pathlib.Path):
    pg_ctl = bin_dir / "pg_ctl.exe"
    pg_isready = bin_dir / "pg_isready.exe"

    # Check if already running
    ready_res = subprocess.run([str(pg_isready), "-h", "127.0.0.1", "-p", "5432"], capture_output=True, text=True)
    if ready_res.returncode == 0:
        log("PostgreSQL이 이미 실행 중입니다 (127.0.0.1:5432)")
        return

    cmd = [
        str(pg_ctl),
        "-D", str(DATA_DIR),
        "-l", str(LOG_FILE),
        "start"
    ]
    log(f"pg_ctl start 실행: {' '.join(cmd)}")
    subprocess.run(cmd, check=True)

    # Wait for ready
    log("PostgreSQL 준비 대기 중...")
    for _ in range(20):
        time.sleep(1)
        res = subprocess.run([str(pg_isready), "-h", "127.0.0.1", "-p", "5432"], capture_output=True, text=True)
        if res.returncode == 0:
            log(f"PostgreSQL 준비 완료: {res.stdout.strip()}")
            return
    log("PostgreSQL 기동 대기 시간 초과")
    if LOG_FILE.exists():
        log(f"PostgreSQL 로그:\n{LOG_FILE.read_text(errors='replace')[-1000:]}")
    sys.exit(1)


def create_databases(bin_dir: pathlib.Path):
    createdb = bin_dir / "createdb.exe"
    for db in ["paper_company", "paper_company_test"]:
        cmd = [str(createdb), "-h", "127.0.0.1", "-p", "5432", "-U", "postgres", db]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode == 0:
            log(f"데이터베이스 생성 성공: {db}")
        elif "already exists" in res.stderr:
            log(f"데이터베이스가 이미 존재합니다: {db}")
        else:
            log(f"데이터베이스 생성 알림 ({db}): {res.stderr.strip()}")


def add_to_user_path(bin_dir: pathlib.Path):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment", 0, winreg.KEY_ALL_ACCESS) as key:
            try:
                curr_path, _ = winreg.QueryValueEx(key, "Path")
            except FileNotFoundError:
                curr_path = ""
            if str(bin_dir) not in curr_path:
                new_path = f"{str(bin_dir)};{curr_path}" if curr_path else str(bin_dir)
                winreg.SetValueEx(key, "Path", 0, winreg.REG_EXPAND_SZ, new_path)
                log(f"User PATH에 등록 완료: {bin_dir}")
            else:
                log(f"User PATH에 이미 등록되어 있습니다: {bin_dir}")
    except Exception as e:
        log(f"User PATH 등록 중 예외: {e}")


def verify(bin_dir: pathlib.Path):
    psql = bin_dir / "psql.exe"
    pg_isready = bin_dir / "pg_isready.exe"

    log("=== 검증 결과 ===")
    v_res = subprocess.run([str(psql), "--version"], capture_output=True, text=True)
    log(f"psql --version: {v_res.stdout.strip()}")

    r_res = subprocess.run([str(pg_isready), "-h", "127.0.0.1", "-p", "5432"], capture_output=True, text=True)
    log(f"pg_isready -h 127.0.0.1 -p 5432: {r_res.stdout.strip()}")

    # Test pg_trgm extension in paper_company
    t_res = subprocess.run(
        [str(psql), "-h", "127.0.0.1", "-p", "5432", "-U", "postgres", "-d", "paper_company", "-c", "CREATE EXTENSION IF NOT EXISTS pg_trgm;"],
        capture_output=True, text=True
    )
    log(f"pg_trgm 확장 확인: {t_res.stdout.strip() or t_res.stderr.strip()}")


def main():
    download_zip()
    bin_dir = extract_zip()
    init_db(bin_dir)
    start_postgres(bin_dir)
    create_databases(bin_dir)
    add_to_user_path(bin_dir)
    verify(bin_dir)
    log("로컬 PostgreSQL 16 설정 및 검증 완료!")


if __name__ == "__main__":
    main()

