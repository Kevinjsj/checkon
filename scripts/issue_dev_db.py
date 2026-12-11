"""Provision the W0 PostgreSQL development copy. Run with project Python."""
import argparse
import hashlib
import os
from pathlib import Path
import secrets
import subprocess

from sqlalchemy.engine import make_url
from sqlalchemy import create_engine, text
from checkon.db import database_url
from checkon.settings import PROJECT_ROOT

ROOT = PROJECT_ROOT / "data" / "issue_dev_5433"
CLUSTER = ROOT / "cluster"
BIN = Path(os.environ.get("ISSUE_PG_BIN", str(Path.home() / "pgsql/pgsql/bin")))
ROLE = "issue_dev"
PORT = "5433"


def command(tool, *args, password=None):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("PG")}
    if password:
        env["PGPASSWORD"] = password
    subprocess.run([str(BIN / f"{tool}.exe"), *map(str, args)], env=env, check=True)


def control(action):
    args = ["-D", CLUSTER]
    if action == "start":
        args += ["-l", ROOT / "postgres.log", "-o", "-h 127.0.0.1 -p 5433"]
    command("pg_ctl", action, *args)


def provision():
    ROOT.mkdir(parents=True, exist_ok=True)
    source = make_url(database_url())
    if source.host not in {"localhost", "127.0.0.1", "::1"} or (source.port or 5432) != 5432:
        raise ValueError("W0 requires a local 5432 source")
    dump = ROOT / "source.dump"
    if not dump.exists():
        stage = dump.with_suffix(".partial")
        command("pg_dump", "-w", "-h", source.host, "-p", 5432, "-U", source.username,
                "-d", source.database, "-Fc", "-f", stage, password=source.password)
        stage.replace(dump)
    with dump.open("rb") as stream:
        hashed = hashlib.file_digest(stream, "sha256").hexdigest()
    (ROOT / "source.sha256").write_text(hashed + "\n", encoding="ascii")
    secret = ROOT / "dev.password"
    if not secret.exists():
        secret.write_text(secrets.token_urlsafe(32) + "\n", encoding="ascii")
    password = secret.read_text(encoding="ascii").strip()
    if not (CLUSTER / "PG_VERSION").exists():
        command("initdb", "-D", CLUSTER, "-U", ROLE, "-A", "scram-sha-256",
                "--pwfile", secret, "--encoding=UTF8", "--locale=C")
    status = subprocess.run([str(BIN / "pg_ctl.exe"), "status", "-D", str(CLUSTER)],
                            capture_output=True, check=False)
    if status.returncode != 0:
        control("start")
    if not (ROOT / "restore.complete").exists():
        connect = ("-w", "-h", "127.0.0.1", "-p", PORT, "-U", ROLE)
        admin = source.set(host="127.0.0.1", port=int(PORT), username=ROLE,
                           password=password, database="postgres")
        with create_engine(admin).connect() as connection:
            exists = connection.scalar(text("SELECT EXISTS (SELECT 1 FROM pg_database WHERE datname=:name)"),
                                       {"name": source.database})
        if not exists:
            command("createdb", *connect, source.database, password=password)
        command("pg_restore", *connect, "--no-owner", "--no-privileges", "--exit-on-error",
                "--single-transaction", "-d", source.database, dump, password=password)
        (ROOT / "restore.complete").touch()
    print("Backup SHA-256:", hashed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("provision", "start", "stop", "status"))
    action = parser.parse_args().action
    if action == "provision":
        provision()
    else:
        control(action)
