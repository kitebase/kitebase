"""A backup is a snapshot the engine reads, not a copy of the file.

`cp` on a live SQLite file can be torn, and in WAL mode misses what still sits
in `-wal`. The online backup API reads through the engine and writes a file
that opens cleanly with everything committed so far — while the server runs.
Postgres is dumped by `pg_dump`, a program of its client: the one on the PATH,
or the command config.yaml names, with the password in the environment and the
dump on the standard output. Other engines are refused by name.
"""
import os
import sqlite3
import stat
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

from kitebase.cli import _command_words, db_backup


def app_on(url):
    return SimpleNamespace(engine=sa.create_engine(url))


@pytest.fixture
def live_db(tmp_path):
    path = tmp_path / 'app.sqlite'
    con = sqlite3.connect(path)
    con.execute('PRAGMA journal_mode=WAL')
    con.execute('CREATE TABLE t (id INTEGER PRIMARY KEY, name TEXT)')
    con.execute("INSERT INTO t (name) VALUES ('first')")
    con.commit()
    yield path, con
    con.close()


def test_the_copy_holds_what_is_committed_even_before_a_checkpoint(live_db):
    path, con = live_db
    con.execute("INSERT INTO t (name) VALUES ('in the wal')")
    con.commit()
    assert path.with_name('app.sqlite-wal').exists()

    report, target = db_backup(app_on(f'sqlite:///{path}'))

    rows = sqlite3.connect(target).execute('SELECT name FROM t ORDER BY id').fetchall()
    assert rows == [('first',), ('in the wal',)]
    assert 'Backup written' in report


def test_the_default_name_sits_next_to_the_database_and_is_stamped(live_db):
    path, _ = live_db
    _, target = db_backup(app_on(f'sqlite:///{path}'))
    assert target.startswith(str(path.parent / 'app-'))
    assert target.endswith('.sqlite')


def test_a_directory_keeps_the_original_name(live_db, tmp_path):
    path, _ = live_db
    out = tmp_path / 'backups'
    out.mkdir()
    _, target = db_backup(app_on(f'sqlite:///{path}'), str(out))
    assert target == str(out / 'app.sqlite')


def test_the_database_itself_is_not_a_destination(live_db):
    path, _ = live_db
    with pytest.raises(SystemExit, match='itself'):
        db_backup(app_on(f'sqlite:///{path}'), str(path))


def test_another_engine_is_refused_by_name():
    # No driver needed to be refused: the URL alone names the engine.
    app = SimpleNamespace(engine=SimpleNamespace(url=sa.make_url('mysql://u:p@localhost/db')))
    with pytest.raises(SystemExit, match='mysql'):
        db_backup(app)


# -- Postgres, through a pg_dump that says what it was given ---------------------

if os.name == 'nt':
    SUFFIX = '.cmd'
    FAKE = '@echo args: %*\n@echo password: %PGPASSWORD%\n'
    REFUSING = '@echo server version mismatch>&2\n@exit /b 1\n'
else:
    SUFFIX = ''
    FAKE = '#!/bin/sh\necho "args: $*"\necho "password: $PGPASSWORD"\n'
    REFUSING = '#!/bin/sh\necho "server version mismatch" >&2\nexit 1\n'


def program(tmp_path, body=FAKE):
    path = tmp_path / f'fake_pg_dump{SUFFIX}'
    path.write_text(body, encoding='utf-8')
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return str(path)


def pg_app(tmp_path, command=None):
    config = {'backup': {'pg_dump': command}} if command else {}
    plugins = SimpleNamespace(config=config, media_base=lambda: tmp_path)
    url = sa.make_url('postgresql+psycopg://shop:s3cret@db.example:5433/shop')
    return SimpleNamespace(engine=SimpleNamespace(url=url), plugins=plugins)


def test_a_declared_command_gets_user_and_database_and_the_password_apart(tmp_path):
    report, target = db_backup(pg_app(tmp_path, program(tmp_path)))
    said = open(target, encoding='utf-8').read()
    assert target.startswith(str(tmp_path / 'shop-')) and target.endswith('.dump')
    assert 'args: --format=custom --dbname=shop --username=shop' in said
    assert 'password: s3cret' in said
    assert 's3cret' not in said.split('password:')[0]


def test_the_command_keeps_the_backslashes_of_a_windows_path():
    def words(text):
        return _command_words(text, windows=True)
    assert words(r'C:\pg\bin\pg_dump.exe --no-owner') == [r'C:\pg\bin\pg_dump.exe', '--no-owner']
    assert words(r'"C:\Program Files\pg\pg_dump.exe"') == [r'C:\Program Files\pg\pg_dump.exe']
    assert _command_words(r'/opt/my\ pg/pg_dump -v', windows=False) == ['/opt/my pg/pg_dump', '-v']


def test_pg_dump_on_the_path_gets_the_whole_address_without_the_password(tmp_path, monkeypatch):
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    os.rename(program(tmp_path), bin_dir / f'pg_dump{SUFFIX}')
    monkeypatch.setenv('PATH', str(bin_dir))
    _, target = db_backup(pg_app(tmp_path))
    said = open(target, encoding='utf-8').read()
    assert '--dbname=postgresql://shop@db.example:5433/shop' in said
    assert 'password: s3cret' in said


def test_a_pg_dump_that_is_not_there_says_what_to_install(tmp_path, monkeypatch):
    monkeypatch.setenv('PATH', str(tmp_path / 'nowhere'))
    with pytest.raises(SystemExit, match='docker exec -i -e PGPASSWORD'):
        db_backup(pg_app(tmp_path))
    assert not list(tmp_path.glob('shop-*'))


def test_a_pg_dump_that_refuses_leaves_no_file_and_its_words(tmp_path):
    refusing = program(tmp_path, REFUSING)
    with pytest.raises(SystemExit, match='server version mismatch'):
        db_backup(pg_app(tmp_path, refusing))
    assert not list(tmp_path.glob('shop-*'))


def test_a_failed_dump_never_takes_away_a_file_of_the_same_name(tmp_path, monkeypatch):
    earlier = tmp_path / 'shop.dump'
    earlier.write_text('the backup of before', encoding='utf-8')
    monkeypatch.setenv('PATH', str(tmp_path / 'nowhere'))
    with pytest.raises(SystemExit):
        db_backup(pg_app(tmp_path), str(earlier))
    refusing = program(tmp_path, REFUSING)
    with pytest.raises(SystemExit):
        db_backup(pg_app(tmp_path, refusing), str(earlier))
    assert earlier.read_text(encoding='utf-8') == 'the backup of before'
    assert not list(tmp_path.glob('*.part'))


def test_a_dump_onto_a_file_that_is_there_is_refused(tmp_path):
    earlier = tmp_path / 'shop.dump'
    earlier.write_text('the backup of before', encoding='utf-8')
    with pytest.raises(SystemExit, match='there already'):
        db_backup(pg_app(tmp_path, program(tmp_path)), str(earlier))
    assert earlier.read_text(encoding='utf-8') == 'the backup of before'
