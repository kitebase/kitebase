"""A table written only by the code of its plugin: `generic_writes: false`.

What has to hold: every generic port that writes refuses the table, for the
administrator too (`db` create, update and delete, the tree of a form at the
root and in a collection, a duplicate, the archiving); reading is unchanged;
the plugin's own code writes through the ORM as before; the pages say so, a
form is not editable and a list hides Add and Delete. A table that says
nothing stays open.
"""
import importlib.util

import pytest
import yaml

import kitebase.utils
from kitebase import access
from kitebase.app import App
from kitebase.endpoints import CommandDispatcher
from kitebase.model_base import Base
from kitebase.plugins import PluginsManager
from kitebase.source import Generator

TABLES = {
    'Shelf': {
        'name': 'shelves',
        'columns': [
            {'name': 'id', 'type': 'Integer', 'primary_key': True, 'autoincrement': True},
            {'name': 'name', 'type': 'String', 'length': 60},
        ],
    },
    'Entry': {
        'name': 'entries',
        'generic_writes': False,
        'columns': [
            {'name': 'id', 'type': 'Integer', 'primary_key': True, 'autoincrement': True},
            {'name': 'path', 'type': 'String', 'length': 120},
            {'name': 'shelf_id', 'type': 'Integer',
             'foreign_key': {'target': 'Shelf.id', 'owned': True}},
        ],
    },
}

PAGES = {
    'shelf_form': {'content': {
        'type': 'form', 'source': {'model': 'Shelf'},
        'layout': [{'name': 'name'},
                   {'type': 'collection', 'id': 'entries', 'model': 'Entry', 'fk': 'shelf_id'}],
    }},
    'entry_form': {'content': {'type': 'form', 'source': {'model': 'Entry'}, 'layout': []}},
    'entry_list': {'content': {'type': 'table', 'source': {'model': 'Entry'}}},
}


@pytest.fixture(autouse=True)
def fresh_registry():
    yield
    Base.registry.dispose()
    Base.metadata.clear()
    access.GUARD.reset()


@pytest.fixture
def app(tmp_path, monkeypatch):
    plugin = tmp_path / 'plugins' / 'bench'
    plugin.mkdir(parents=True)
    (plugin / 'config.yaml').write_text(yaml.safe_dump({'name': 'bench', 'version': '0.0.1'}), encoding='utf-8')
    (plugin / 'model.yaml').write_text(yaml.safe_dump({'tables': TABLES}), encoding='utf-8')
    (plugin / 'pages.yaml').write_text(yaml.safe_dump({'pages': PAGES}), encoding='utf-8')
    cfg = tmp_path / 'config.yaml'
    cfg.write_text(yaml.safe_dump({'name': 'bench', 'plugins': ['plugins']}), encoding='utf-8')
    monkeypatch.chdir(tmp_path)

    pm = PluginsManager()
    pm.load_config(str(cfg))
    pm.load_plugins()
    instance = App()
    instance.calc_db(pm)
    source = tmp_path / 'model.py'
    Generator(instance).generate(filename=str(source))
    spec = importlib.util.spec_from_file_location('generic_writes_model', source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    instance.initialize_db(f'sqlite:///{tmp_path / "bench.sqlite"}', module, check_schema=False)
    monkeypatch.setattr(kitebase.utils, 'get_app', lambda: instance)

    # The plugin's own code: the ORM, as before
    with instance.get_session() as session:
        shelf = instance.models['Shelf'](name='A')
        session.add(shelf)
        session.flush()
        session.add(instance.models['Entry'](path='a/1', shelf_id=shelf.id))
        session.commit()
    return instance


def send(operation, parameters):
    return CommandDispatcher().send({'operation': operation, 'parameters': parameters,
                                     'context': {'id': 1, 'username': 'admin', 'is_admin': True}})


def paths(app):
    with app.get_session() as session:
        return [e.path for e in session.query(app.models['Entry']).order_by('id')]


def test_db_refuses_every_write_and_reads(app):
    assert send('db', {'table': 'Entry', 'method': 'get', 'id': 1})['data']['path'] == 'a/1'
    for method, params in (('create', {'data': {'path': 'b', 'shelf_id': 1}}),
                           ('update', {'id': 1, 'data': {'path': 'forged'}}),
                           ('delete', {'id': 1})):
        reply = send('db', {'table': 'Entry', 'method': method, **params})
        assert reply['code'] == 403 and 'own operations' in reply['message'], reply
    assert paths(app) == ['a/1']


def test_the_tree_refuses_it_at_the_root_and_in_a_collection(app):
    reply = send('save_tree', {'page': 'entry_form', 'root': {
        'op': 'update', 'id': 1, 'values': {'path': 'forged'}}})
    assert reply['code'] == 403
    reply = send('save_tree', {'page': 'shelf_form', 'root': {
        'op': 'update', 'id': 1, 'values': {'name': 'B'},
        'children': {'entries': [{'op': 'create', 'id': -2, 'values': {'path': 'x'}}]}}})
    assert reply['code'] == 403
    assert paths(app) == ['a/1']
    with app.get_session() as session:
        assert session.get(app.models['Shelf'], 1).name == 'A'


def test_an_open_table_is_untouched(app):
    reply = send('db', {'table': 'Shelf', 'method': 'update', 'id': 1, 'data': {'name': 'B'}})
    assert reply['status'] == 'success', reply
    assert access.generic_writes('Shelf') and not access.generic_writes('Entry')


def test_the_pages_say_so(app):
    form = send('get_page', {'id': 'entry_form'})['data']
    assert form['content']['policy']['editable'] is False
    listed = send('get_page', {'id': 'entry_list'})['data']
    assert listed['content']['navigator']['hide'] == ['add', 'delete']
    shelf = send('get_page', {'id': 'shelf_form'})['data']['content']
    assert (shelf.get('policy') or {}).get('editable') is not False
