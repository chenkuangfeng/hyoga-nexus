"""SQLite reads must not wait for the database's single writer lock."""
from __future__ import annotations

import sqlite3
import time

from sqlalchemy import event, text

from nexus_platform.persistence.database import create_database_engine, read_transaction, session_factory


def _engine(tmp_path):
    path = tmp_path / 'reads.db'
    engine = create_database_engine(f'sqlite:///{path}')

    # Keep the regression test fast when the policy regresses to BEGIN IMMEDIATE.
    @event.listens_for(engine, 'connect')
    def lower_busy_timeout(dbapi_connection, _record):
        dbapi_connection.execute('PRAGMA busy_timeout = 100')

    with engine.begin() as connection:
        connection.exec_driver_sql('CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT NOT NULL)')
    return path, engine


def test_automatic_read_does_not_wait_for_a_writer(tmp_path):
    path, engine = _engine(tmp_path)
    factory = session_factory(engine)
    writer = sqlite3.connect(path, isolation_level=None)
    try:
        writer.execute('PRAGMA journal_mode = WAL')
        writer.execute('BEGIN IMMEDIATE')
        writer.execute("INSERT INTO items VALUES (1, 'uncommitted')")

        started = time.monotonic()
        with factory() as session:
            assert session.execute(text('SELECT id FROM items')).all() == []
        # BEGIN IMMEDIATE would time out after 100 ms; a WAL reader returns without waiting.
        assert time.monotonic() - started < 0.5
    finally:
        writer.execute('ROLLBACK')
        writer.close()
        engine.dispose()


def test_first_write_still_takes_the_writer_lock(tmp_path):
    _path, engine = _engine(tmp_path)
    statements = []

    @event.listens_for(engine, 'before_cursor_execute')
    def record(_connection, _cursor, statement, _params, _context, _many):
        statements.append(statement)

    try:
        with session_factory(engine)() as session:
            session.execute(text("INSERT INTO items VALUES (1, 'committed')"))
            session.commit()
        assert 'BEGIN IMMEDIATE' in statements
    finally:
        engine.dispose()


def test_explicit_write_transaction_takes_the_writer_lock(tmp_path):
    _path, engine = _engine(tmp_path)
    statements = []

    @event.listens_for(engine, 'before_cursor_execute')
    def record(_connection, _cursor, statement, _params, _context, _many):
        statements.append(statement)

    try:
        with session_factory(engine)() as session:
            with session.begin():
                session.execute(text('SELECT 1'))
        assert 'BEGIN IMMEDIATE' in statements
    finally:
        engine.dispose()


def test_read_transaction_leaves_the_session_ready_for_a_write(tmp_path):
    _path, engine = _engine(tmp_path)
    try:
        with session_factory(engine)() as session:
            with read_transaction(session):
                assert session.execute(text('SELECT id FROM items')).all() == []
            with session.begin():
                session.execute(text("INSERT INTO items VALUES (1, 'after-read')"))
        with session_factory(engine)() as session:
            assert session.execute(text('SELECT id FROM items')).all() == [(1,)]
    finally:
        engine.dispose()
