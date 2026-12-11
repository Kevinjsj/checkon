"""Run Alembic only against the W0 development cluster."""
import os
import sys

from alembic.config import main
from sqlalchemy.engine import make_url

from issue_dev_db import ROLE, ROOT
from checkon.db import database_url
from checkon.settings import get_settings


if __name__ == "__main__":
    if not (ROOT / "restore.complete").exists():
        raise SystemExit("W0 development restore is incomplete.")
    source = make_url(database_url())
    password = (ROOT / "dev.password").read_text(encoding="ascii").strip()
    target = source.set(host="127.0.0.1", port=5433, username=ROLE, password=password)
    os.environ["APP_DATABASE_URL"] = target.render_as_string(hide_password=False)
    get_settings.cache_clear()
    if make_url(database_url()).port != 5433:
        raise SystemExit("Refusing to migrate outside development port 5433.")
    main(argv=sys.argv[1:])
