"""Read-only W7 operator commands for the development issue-discovery database."""
from __future__ import annotations

import argparse
import json

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from issue_dev_db import ROLE, ROOT
from checkon.db import database_url


def connection():
    url = make_url(database_url()).set(host="127.0.0.1", port=5433, username=ROLE,
                                    password=(ROOT / "dev.password").read_text(encoding="ascii").strip())
    engine = create_engine(url, hide_parameters=True)
    db = engine.connect()
    db.execute(text("SET TRANSACTION READ ONLY"))
    if db.scalar(text("SELECT inet_server_port()")) != 5433:
        db.close()
        raise RuntimeError("Expected development port 5433")
    return db


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    command = parser.add_subparsers(dest="command", required=True)
    flags = command.add_parser("flags")
    flags.add_argument("action", choices=("list",))
    metrics = command.add_parser("metrics")
    metrics.add_argument("action", choices=("report",))
    facts = command.add_parser("facts")
    facts.add_argument("action", choices=("propose-types",))
    args = parser.parse_args()
    with connection() as db:
        if args.command == "flags":
            records = db.execute(text("SELECT key,enabled,note,updated_at FROM feature_flags ORDER BY key")).mappings()
        elif args.command == "metrics":
            records = db.execute(text("""SELECT event_type,count(*) AS count FROM pipeline_metrics_events
                GROUP BY event_type ORDER BY count(*) DESC,event_type""")).mappings()
        else:
            records = db.execute(text("""SELECT verb_norm,occurrences,domain_counts,status,proposed_type
                FROM other_verb_stats WHERE status='open' ORDER BY occurrences DESC,verb_norm LIMIT 100""")).mappings()
        print(json.dumps([dict(row) for row in records], ensure_ascii=False, default=str, indent=2))


if __name__ == "__main__":
    main()
