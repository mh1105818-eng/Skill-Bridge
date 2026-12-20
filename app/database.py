from collections.abc import Iterator

from sqlalchemy import event, inspect, text
from sqlalchemy.pool import NullPool
from sqlmodel import Session, SQLModel, create_engine

from app.config import ON_VERCEL, get_settings

settings = get_settings()


def _normalize_url(url: str) -> str:
    """Hosted Postgres (Neon, Supabase) hands out postgres:// URLs; SQLAlchemy needs the psycopg 3 driver named."""
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


_url = _normalize_url(settings.database_url)
_connect_args = {"check_same_thread": False} if _url.startswith("sqlite") else {}
# Serverless instances freeze between requests, so pooled connections go stale; open one per request there.
_pool_args = {"poolclass": NullPool} if ON_VERCEL else {"pool_pre_ping": True}
engine = create_engine(_url, connect_args=_connect_args, **_pool_args)

if _url.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_conn, _):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA journal_mode=WAL")  # background jobs write while pages read
        cur.close()


def init_db() -> None:
    from app import models  # noqa: F401  (registers tables)
    SQLModel.metadata.create_all(engine)
    _add_missing_columns()


def _add_missing_columns() -> None:
    """create_all() never alters existing tables, so add columns introduced after a
    database was first created. Enough for a local single-user app; use Alembic beyond that."""
    insp = inspect(engine)
    with engine.begin() as conn:
        for table in SQLModel.metadata.sorted_tables:
            if not insp.has_table(table.name):
                continue
            existing = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name not in existing:
                    col_type = col.type.compile(engine.dialect)
                    default = " DEFAULT ''" if col_type.upper().startswith("VARCHAR") else ""
                    conn.execute(text(f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {col_type}{default}'))


def get_session() -> Iterator[Session]:
    with Session(engine) as session:
        yield session
