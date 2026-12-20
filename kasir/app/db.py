"""Database engine and sessions.

Every transaction starts with SET LOCAL app.company_id (through set_config(..., true)) and the
WIB time zone, so Row-Level Security sees the current company. The value lives in session.info
and is re-applied by the after_begin hook, so it survives commits inside one request.
"""
import contextvars
import time
from dataclasses import dataclass, field

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool

from .config import settings


@dataclass
class QueryStats:
    count: int = 0
    seconds: float = 0.0
    statements: list[str] = field(default_factory=list)


_stats: contextvars.ContextVar[QueryStats | None] = contextvars.ContextVar("query_stats", default=None)


def start_stats() -> QueryStats:
    s = QueryStats()
    _stats.set(s)
    return s


def current_stats() -> QueryStats | None:
    return _stats.get()


def make_engine(url: str):
    kw: dict = {"pool_pre_ping": True, "future": True}
    if settings.serverless:
        kw["poolclass"] = NullPool  # serverless: no pool survives between invocations
        # Supabase's transaction pooler (port 6543) cannot keep prepared statements between transactions.
        kw["connect_args"] = {"prepare_threshold": None}
    else:
        kw.update(pool_size=5, max_overflow=10)
    eng = create_engine(url, **kw)

    @event.listens_for(eng, "before_cursor_execute")
    def _before(conn, cursor, statement, params, context, executemany):  # noqa: ANN001
        conn.info.setdefault("t0", []).append(time.perf_counter())

    @event.listens_for(eng, "after_cursor_execute")
    def _after(conn, cursor, statement, params, context, executemany):  # noqa: ANN001
        t0 = conn.info["t0"].pop()
        s = _stats.get()
        if s is not None and not statement.lstrip().lower().startswith("select set_config('app.company_id'"):
            s.count += 1
            s.seconds += time.perf_counter() - t0
            s.statements.append(statement)

    return eng


engine = make_engine(settings.database_url)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, autoflush=True)

_SET = text("select set_config('app.company_id', :cid, true), set_config('timezone', 'Asia/Jakarta', true)")


@event.listens_for(SessionLocal, "after_begin")
def _apply_tenant(session: Session, transaction, connection) -> None:  # noqa: ANN001
    cid = session.info.get("company_id")
    connection.execute(_SET, {"cid": str(cid) if cid else ""})


def set_company(db: Session, company_id) -> None:
    """Switch this session (current and later transactions) to a company."""
    db.info["company_id"] = company_id
    db.execute(_SET, {"cid": str(company_id) if company_id else ""})
