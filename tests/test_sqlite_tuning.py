"""SQLite tuned for many users: WAL, synchronous NORMAL, a busy timeout, and
the foreign keys enforced as on any other database.

The pragmas hold on every connection the engine opens, and a copy made with
the backup API carries the rows still sitting in the -wal file.
"""
import sqlite3

import pytest
import sqlalchemy as sa

from kitebase.store import tune_sqlite


def _pragmas(conn):
    return tuple(conn.exec_driver_sql(f'PRAGMA {name}').scalar()
                 for name in ('journal_mode', 'synchronous', 'busy_timeout'))


def test_every_connection_is_tuned(tmp_path):
    engine = sa.create_engine(f'sqlite:///{tmp_path / "app.sqlite"}')
    tune_sqlite(engine)
    with engine.connect() as a, engine.connect() as b:
        # synchronous NORMAL is 1
        assert _pragmas(a) == ('wal', 1, 5000)
        assert _pragmas(b) == ('wal', 1, 5000)
        assert a.exec_driver_sql('PRAGMA foreign_keys').scalar() == 1


def test_memory_database_keeps_its_journal(tmp_path):
    engine = sa.create_engine('sqlite://')
    tune_sqlite(engine)
    with engine.connect() as conn:
        assert _pragmas(conn) == ('memory', 1, 5000)


def test_untuned_engine_is_left_alone(tmp_path):
    engine = sa.create_engine(f'sqlite:///{tmp_path / "plain.sqlite"}')
    with engine.connect() as conn:
        assert conn.exec_driver_sql('PRAGMA journal_mode').scalar() == 'delete'


def test_backup_copies_rows_still_in_the_wal(tmp_path):
    source = tmp_path / 'app.sqlite'
    engine = sa.create_engine(f'sqlite:///{source}')
    tune_sqlite(engine)
    with engine.connect() as reader:
        # An open connection keeps the rows in the -wal file, uncheckpointed.
        reader.exec_driver_sql('SELECT 1')
        with engine.begin() as conn:
            conn.exec_driver_sql('CREATE TABLE t (n INTEGER)')
            conn.exec_driver_sql('INSERT INTO t VALUES (1), (2), (3)')
        assert (tmp_path / 'app.sqlite-wal').stat().st_size > 0

        target = tmp_path / 'copy.sqlite'
        with sqlite3.connect(str(source)) as src, sqlite3.connect(str(target)) as out:
            src.backup(out)
    with sqlite3.connect(str(target)) as copy:
        assert copy.execute('SELECT count(*) FROM t').fetchone() == (3,)


def test_a_row_pointing_at_nothing_is_refused(tmp_path):
    engine = sa.create_engine(f'sqlite:///{tmp_path / "fk.sqlite"}')
    tune_sqlite(engine)
    with engine.begin() as conn:
        conn.exec_driver_sql('CREATE TABLE a (id INTEGER PRIMARY KEY)')
        conn.exec_driver_sql('CREATE TABLE b (id INTEGER PRIMARY KEY, a_id INTEGER REFERENCES a(id))')
    with pytest.raises(sa.exc.IntegrityError):
        with engine.begin() as conn:
            conn.exec_driver_sql('INSERT INTO b VALUES (1, 7)')
