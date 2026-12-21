"""Every table has a primary key, and a record is opened by a key of one column.

The ORM cannot map a table without a key, and says so in its own terms; the
schema refuses it first, naming the table and the line that fixes it. A key of
several columns maps and is read through `query`, so it is not refused: check
says what it costs.
"""
import pytest
import yaml

from kitebase.app import App
from kitebase.diagnostics import run_checks
from kitebase.plugins import PluginsManager


def build(tmp_path, monkeypatch, tables):
    plugin = tmp_path / 'plugins' / 'sensors'
    plugin.mkdir(parents=True)
    (plugin / 'config.yaml').write_text(
        yaml.safe_dump({'name': 'sensors', 'version': '0.0.1'}), encoding='utf-8')
    (plugin / 'model.yaml').write_text(yaml.safe_dump({'tables': tables}), encoding='utf-8')
    cfg = tmp_path / 'config.yaml'
    cfg.write_text(yaml.safe_dump({'name': 'test', 'plugins': ['plugins']}), encoding='utf-8')
    monkeypatch.chdir(tmp_path)

    manager = PluginsManager()
    manager.load_config(str(cfg))
    manager.load_plugins()
    app = App()
    app.calc_db(manager)
    return app


def reading(**key):
    return {'Reading': {'columns': [
        {'name': 'sensor', 'type': 'String', **key},
        {'name': 'at', 'type': 'DateTime', **key},
        {'name': 'value', 'type': 'Float'},
    ]}}


def test_a_table_without_a_key_is_refused_with_the_fix(tmp_path, monkeypatch):
    with pytest.raises(ValueError) as refused:
        build(tmp_path, monkeypatch, reading())
    message = str(refused.value)
    assert "Table 'Reading' (sensors) has no primary key" in message
    assert 'type: ID' in message
    assert 'unique: true' in message


def test_a_key_of_several_columns_is_said_not_refused(tmp_path, monkeypatch):
    app = build(tmp_path, monkeypatch, reading(primary_key=True))
    said = [i for i in run_checks(app) if i['code'] == 'key-composite']
    assert len(said) == 1
    assert said[0]['severity'] == 'info'
    assert said[0]['path'] == 'tables.Reading'
    assert said[0]['plugin'] == 'sensors'
    assert 'sensor, at' in said[0]['message']


def test_a_key_of_one_column_says_nothing(tmp_path, monkeypatch):
    tables = reading()
    tables['Reading']['columns'].insert(
        0, {'name': 'id', 'type': 'Integer', 'primary_key': True, 'autoincrement': True})
    app = build(tmp_path, monkeypatch, tables)
    assert not [i for i in run_checks(app) if i['code'] == 'key-composite']
