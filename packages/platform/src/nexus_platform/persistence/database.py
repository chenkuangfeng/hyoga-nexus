from __future__ import annotations

import re
import threading
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, SessionTransactionOrigin, sessionmaker
from sqlalchemy.sql import Select
from sqlalchemy.sql.ddl import DDLElement
from sqlalchemy.sql.dml import UpdateBase

from nexus_platform.configuration import resolve_database_url


def create_database_engine(url: str | None = None, *, echo: bool = False, pool_size: int | None = None) -> Engine:
    """Build an engine from an explicit URL or shared deployment configuration.

    Configuration errors are safe to display; no connection is opened until use.
    SQLite connection options remain available for isolated tests. ``pool_size`` sets how many connections the
    pool keeps (and, with no overflow, the most it opens); None keeps SQLAlchemy's defaults. It is ignored for
    in-memory SQLite, which uses a single shared connection.
    """
    database_url = resolve_database_url(url)
    options: dict[str, object] = {"pool_pre_ping": True, "echo": echo}
    if database_url.startswith("sqlite"):
        options["connect_args"] = {"check_same_thread": False}
    in_memory = database_url in ("sqlite://", "sqlite:///:memory:") or ":memory:" in database_url
    if pool_size is not None and not in_memory:
        options["pool_size"], options["max_overflow"] = pool_size, 0
    engine = create_engine(database_url, **options)
    if database_url.startswith("sqlite") and not in_memory:
        configure_sqlite_concurrency(engine)
    return engine


#: Seconds a SQLite writer waits for the lock before giving up.
SQLITE_BUSY_TIMEOUT_SECONDS = 30


def configure_sqlite_concurrency(engine: Engine) -> None:
    """Let writes queue while keeping ordinary reads outside SQLite's writer lock.

    SQLite allows one writer. Automatic transactions are therefore split by their first statement: a write
    starts ``BEGIN IMMEDIATE`` so concurrent writers wait on ``busy_timeout``, while a read stays in DB-API
    autocommit and takes no database transaction or writer lock. An explicit ``Session.begin()`` marks a write
    transaction and still takes the writer lock immediately. Read-only API work must not use ``Session.begin()``;
    the few helpers that need to clear an implicit read transaction use :func:`read_transaction`.

    WAL remains enabled so a reader never waits for a writer. This differs from SQLAlchemy's usual SQLite recipe,
    which starts every transaction with ``BEGIN IMMEDIATE`` and consequently serialises all read polling behind
    long-running writers.
    """
    # The after_begin hook is installed once on Session; this marker limits it to engines configured here.
    engine._nexus_sqlite_concurrency = True  # type: ignore[attr-defined]
    _install_sqlite_session_hook()

    @event.listens_for(engine, "connect")
    def _connect(dbapi_connection, _record):
        dbapi_connection.isolation_level = None  # the driver must not start transactions on its own
        dbapi_connection.execute(f"PRAGMA busy_timeout = {SQLITE_BUSY_TIMEOUT_SECONDS * 1000}")
        dbapi_connection.execute("PRAGMA journal_mode = WAL")

    @event.listens_for(engine, "before_execute")
    def _before_execute(connection, clauseelement, _multiparams, _params, _execution_options):
        dbapi = connection.connection.driver_connection
        if dbapi.in_transaction:
            return
        if _sqlite_statement_mode(clauseelement) == "write":
            connection.exec_driver_sql("BEGIN IMMEDIATE")


_SESSION_HOOK_LOCK = threading.Lock()
_SESSION_HOOK_INSTALLED = False


def _install_sqlite_session_hook() -> None:
    """Start explicit Session transactions as writers, while leaving implicit reads lock-free."""
    global _SESSION_HOOK_INSTALLED
    with _SESSION_HOOK_LOCK:
        if _SESSION_HOOK_INSTALLED:
            return

        @event.listens_for(Session, "after_begin")
        def _after_begin(_session, transaction, connection):
            if not getattr(connection.engine, "_nexus_sqlite_concurrency", False):
                return
            if transaction.origin is not SessionTransactionOrigin.BEGIN:
                return
            dbapi = connection.connection.driver_connection
            if not dbapi.in_transaction:
                connection.exec_driver_sql("BEGIN IMMEDIATE")

        _SESSION_HOOK_INSTALLED = True


_LEADING_SQL_NOISE = re.compile(r"\A(?:\s+|--[^\n]*(?:\n|\Z)|/\*.*?\*/)*", re.DOTALL)
_WRITE_KEYWORDS = frozenset({
    "ALTER", "ANALYZE", "ATTACH", "CREATE", "DELETE", "DETACH", "DROP", "INSERT", "REINDEX", "REPLACE",
    "TRUNCATE", "UPDATE",
})
_NON_TRANSACTION_KEYWORDS = frozenset({
    "BEGIN", "COMMIT", "END", "PRAGMA", "RELEASE", "ROLLBACK", "SAVEPOINT", "VACUUM",
})


def _sqlite_statement_mode(clauseelement) -> str:
    """Classify one statement as ``write``, ``read`` or ``skip`` for SQLite transaction control."""
    if isinstance(clauseelement, UpdateBase) or isinstance(clauseelement, DDLElement):
        return "write"
    if isinstance(clauseelement, Select):
        return "read"
    try:
        sql = str(clauseelement)
    except Exception:
        return "write"
    sql = _LEADING_SQL_NOISE.sub("", sql, count=1).lstrip()
    if not sql:
        return "read"
    keyword = sql.split(None, 1)[0].upper()
    if keyword in _NON_TRANSACTION_KEYWORDS:
        return "skip"
    if keyword == "WITH":
        return "write" if re.search(r"\b(?:INSERT|UPDATE|DELETE|REPLACE)\b", sql, re.IGNORECASE) else "read"
    return "write" if keyword in _WRITE_KEYWORDS else "read"


@contextmanager
def read_transaction(session: Session) -> Iterator[Session]:
    """Run read-only work and finish the Session's implicit transaction when it exits.

    SQLite implicit reads do not open a database transaction under the concurrency policy above, but the
    SQLAlchemy Session still tracks a transaction. Finishing it lets a later ``session.begin()`` write proceed.
    Callers must not write inside this scope; use an explicit ``session.begin()`` for writes.
    """
    try:
        yield session
    except BaseException:
        session.rollback()
        raise
    else:
        session.commit()


def session_factory(engine: Engine) -> sessionmaker[Session]:
    # Releasing admissions on terminal Runs must apply to every session this factory creates.
    from nexus_platform.runs.session_ledger import install_run_terminal_hook
    install_run_terminal_hook()
    from nexus_platform.runs.bus.hook import install_run_event_hook
    install_run_event_hook()
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)


def session_dependency(factory: sessionmaker[Session]) -> Iterator[Session]:
    session = factory()
    try:
        yield session
    finally:
        session.close()
