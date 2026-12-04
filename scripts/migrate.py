"""Apply frozen revisions with a dedicated DDL principal, outside the API processes."""
import os

from alembic import command
from alembic.config import Config
from sqlalchemy.engine import URL

for service in ("control", "order", "payment", "inventory", "shipping"):
    cfg = Config("alembic.ini")
    cfg.attributes["url"] = URL.create("postgresql+psycopg", username="saga_migrator",
        password=os.environ["MIGRATION_PASSWORD"], host=os.getenv("PGHOST","postgres"), database="svc_"+service)
    command.upgrade(cfg, "head")
    print(f"{service}: migration head reached")
