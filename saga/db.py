import os
from functools import lru_cache
from contextlib import contextmanager
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

@lru_cache(maxsize=10)
def engine(service: str):
    return create_engine(os.environ[service.upper()+"_DATABASE_URL"], pool_pre_ping=True,
                         pool_size=5, max_overflow=5, connect_args={"connect_timeout":5})

@contextmanager
def transaction(service, tenant):
    with Session(engine(service)) as db, db.begin():
        db.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t":str(tenant)})
        yield db
