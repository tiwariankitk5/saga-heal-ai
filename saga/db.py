import os
import certifi
from functools import lru_cache
from contextlib import contextmanager
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

@lru_cache(maxsize=10)
def engine(service: str):
    production = os.getenv("ENVIRONMENT") == "production"
    connect_args = {"connect_timeout": 5}
    if production:
        connect_args["sslmode"] = "verify-full"
        connect_args["sslrootcert"] = certifi.where()
    return create_engine(os.environ[service.upper()+"_DATABASE_URL"], pool_pre_ping=True,
                         pool_size=2 if production else 5, max_overflow=1 if production else 5,
                         pool_timeout=10, pool_recycle=300, connect_args=connect_args)

@contextmanager
def transaction(service, tenant):
    with Session(engine(service)) as db, db.begin():
        db.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t":str(tenant)})
        yield db
