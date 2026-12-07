"""The suggestions of a free-text column (kitebase/suggest.py).

What has to hold: the short forms expand (true is the history, a list is the
curated list); a curated table is read in the column it labels its rows with,
unless the column names another, and in the order of its key; the form field
carries the expanded declaration; a suggest that names what is not there is
said by `check`.
"""
import pytest
import yaml

from kitebase import suggest
from kitebase.app import App
from kitebase.model_base import Base
from kitebase.pages import field_from_column
from kitebase.plugins import PluginsManager

ID = {'name': 'id', 'type': 'Integer', 'primary_key': True, 'autoincrement': True}

TABLES = {
    'Sheet': {'name': 'sheets', 'columns': [
        ID, {'name': 'name', 'type': 'String', 'length': 20},
        {'name': 'code', 'type': 'String', 'length': 5}]},
    'Job': {'name': 'jobs', 'columns': [
        ID,
        {'name': 'quoted_on', 'type': 'Date'},
        {'name': 'size', 'type': 'String', 'length': 30, 'suggest': True},
        {'name': 'cover', 'type': 'String', 'length': 30, 'suggest': ['A4', 'A5']},
        {'name': 'sheet', 'type': 'String', 'length': 20, 'suggest': {
            'list': ['70X100'], 'table': 'Sheet',
            'history': {'date': 'quoted_on', 'days': 730}}},
        {'name': 'sheet_code', 'type': 'String', 'length': 5,
         'suggest': {'table': 'Sheet', 'field': 'code'}},
        {'name': 'plain', 'type': 'String', 'length': 5},
    ]},
    # Every way to get it wrong, one column each
    'Wrong': {'name': 'wrong', 'columns': [
        ID,
        {'name': 'shape', 'type': 'String', 'suggest': 'yes'},
        {'name': 'table', 'type': 'String', 'suggest': {'table': 'Missing'}},
        {'name': 'field', 'type': 'String', 'suggest': {'table': 'Sheet', 'field': 'colour'}},
        {'name': 'date', 'type': 'String', 'suggest': {'history': {'date': 'when', 'days': 30}}},
        {'name': 'days', 'type': 'String', 'suggest': {'history': {'days': 30}}},
    ]},
}


@pytest.fixture
def app(tmp_path, monkeypatch):
    plugin = tmp_path / 'plugins' / 'bench'
    plugin.mkdir(parents=True)
    (plugin / 'config.yaml').write_text(yaml.safe_dump({'name': 'bench', 'version': '0.0.1'}), encoding='utf-8')
    (plugin / 'model.yaml').write_text(yaml.safe_dump({'tables': TABLES}), encoding='utf-8')
    (tmp_path / 'config.yaml').write_text(yaml.safe_dump({'name': 'bench', 'plugins': ['plugins']}), encoding='utf-8')
    monkeypatch.chdir(tmp_path)
    pm = PluginsManager()
    pm.load_config('config.yaml')
    pm.load_plugins()
    instance = App()
    instance.calc_db(pm)
    yield instance
    Base.registry.dispose()
    Base.metadata.clear()


def field(app, table, name):
    col = next(c for c in app.tables[table].effective_columns if c.name == name)
    return field_from_column(col)


def test_true_is_the_history_and_a_list_is_curated(app):
    assert field(app, 'Job', 'size')['suggest'] == {'history': {}}
    assert field(app, 'Job', 'cover')['suggest'] == {'list': ['A4', 'A5']}


def test_a_curated_table_is_read_in_its_label_and_in_the_order_of_its_key(app):
    assert field(app, 'Job', 'sheet')['suggest'] == {
        'list': ['70X100'],
        'table': {'model': 'Sheet', 'field': 'name', 'order': 'id'},
        'history': {'date': 'quoted_on', 'days': 730},
    }
    assert field(app, 'Job', 'sheet_code')['suggest']['table']['field'] == 'code'


def test_a_column_without_suggest_has_none(app):
    assert 'suggest' not in field(app, 'Job', 'plain')


def test_what_is_not_there_is_said(app):
    found = {(i['code'], i['path']) for i in suggest.diagnose(app)}
    assert found == {
        ('suggest-malformed', 'tables.Wrong.shape.suggest'),
        ('suggest-table', 'tables.Wrong.table.suggest'),
        ('suggest-field', 'tables.Wrong.field.suggest'),
        ('suggest-date', 'tables.Wrong.date.suggest'),
        ('suggest-date', 'tables.Wrong.days.suggest'),
    }
