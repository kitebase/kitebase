"""
A tree carries the virtual columns the query can compute, as a record read by
the db port does: those whose hybrid property has an SQL expression.
"""
import importlib.util
import sys

import pytest
import yaml

import kitebase.utils
from kitebase.app import App
from kitebase.endpoints import CommandDispatcher
from kitebase.model_base import Base
from kitebase.plugins import PluginsManager
from kitebase.source import Generator

TABLES = {
    'Doc': {
        'name': 'docs',
        'columns': [
            {'name': 'id', 'type': 'Integer', 'primary_key': True, 'autoincrement': True},
            {'name': 'title', 'type': 'String', 'length': 60},
        ],
    },
    'Row': {
        'name': 'rows',
        'columns': [
            {'name': 'id', 'type': 'Integer', 'primary_key': True, 'autoincrement': True},
            {'name': 'qty', 'type': 'Integer'},
            {'name': 'doc_id', 'type': 'Integer', 'foreign_key': {'target': 'Doc.id', 'owned': True}},
            {'name': 'double', 'type': 'Integer', 'virtual': True},
            {'name': 'python_only', 'type': 'Integer', 'virtual': True},
        ],
    },
}

PAGES = {'doc_form': {'content': {
    'type': 'form', 'source': {'model': 'Doc'},
    'layout': [{'name': 'title'},
               {'type': 'collection', 'id': 'rows', 'model': 'Row', 'fk': 'doc_id'}],
}}}

MIXIN = '''
from sqlalchemy.ext.hybrid import hybrid_property


class Row:
    @hybrid_property
    def double(self):
        return (self.qty or 0) * 2

    @double.expression
    def double(cls):
        return cls.qty * 2

    # No expression: the query cannot compute it, so a tree leaves it out
    @hybrid_property
    def python_only(self):
        return 1
'''


@pytest.fixture(autouse=True)
def fresh_registry():
    yield
    Base.registry.dispose()
    Base.metadata.clear()
    # Each test builds the plugin again, in a folder of its own
    for name in [m for m in sys.modules if m == 'treevirt' or m.startswith('treevirt.')]:
        del sys.modules[name]


@pytest.fixture
def app(tmp_path, monkeypatch):
    plugin = tmp_path / 'plugins' / 'treevirt'
    plugin.mkdir(parents=True)
    (plugin / 'config.yaml').write_text(yaml.safe_dump({'name': 'treevirt', 'version': '0.0.1'}), encoding='utf-8')
    (plugin / 'model.yaml').write_text(yaml.safe_dump({'tables': TABLES}), encoding='utf-8')
    (plugin / 'pages.yaml').write_text(yaml.safe_dump({'pages': PAGES}), encoding='utf-8')
    (plugin / 'rowmixin.py').write_text(MIXIN, encoding='utf-8')

    cfg = tmp_path / 'config.yaml'
    cfg.write_text(yaml.safe_dump({'name': 'treevirt', 'plugins': ['plugins']}), encoding='utf-8')
    monkeypatch.chdir(tmp_path)

    pm = PluginsManager()
    pm.load_config(str(cfg))
    pm.load_plugins()

    instance = App()
    instance.calc_db(pm)
    source = tmp_path / 'model.py'
    Generator(instance).generate(filename=str(source))
    spec = importlib.util.spec_from_file_location('treevirt_model', source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    instance.initialize_db(f'sqlite:///{tmp_path / "bench.sqlite"}', module, check_schema=False)
    monkeypatch.setattr(kitebase.utils, 'get_app', lambda: instance)

    with instance.get_session() as session:
        doc = instance.models['Doc'](title='A')
        session.add(doc)
        session.flush()
        session.add(instance.models['Row'](qty=3, doc_id=doc.id))
        session.commit()
    return instance


def test_a_tree_carries_the_virtual_columns_with_an_expression(app):
    res = CommandDispatcher().send({'operation': 'load_tree',
                                    'parameters': {'page': 'doc_form', 'id': 1}})

    assert res['status'] == 'success', res
    row = res['data']['children']['rows'][0]['values']
    assert row['double'] == 6
    assert 'python_only' not in row


def test_a_tree_saved_with_the_virtual_columns_it_read_writes_the_rest(app):
    """A form sends back its draft, the computed columns included: they are
    not given to the row, which has nowhere to put them."""
    res = CommandDispatcher().send({'operation': 'save_tree', 'parameters': {
        'page': 'doc_form',
        'root': {'id': 1, 'op': 'update', 'values': {}, 'children': {'rows': [
            {'id': 1, 'op': 'update', 'values': {'qty': 4, 'double': 6, 'python_only': 1}},
            {'id': -1, 'op': 'create', 'values': {'qty': 5, 'double': 0, 'python_only': 1}},
        ]}},
    }})
    assert res['status'] == 'success', res

    with app.get_session() as session:
        rows = session.query(app.models['Row']).order_by('id').all()
        assert [(r.qty, r.double) for r in rows] == [(4, 8), (5, 10)]


def test_a_record_created_through_the_port_with_a_virtual_column_is_written(app):
    res = CommandDispatcher().send({'operation': 'db', 'parameters': {
        'table': 'Row', 'method': 'create', 'data': {'qty': 7, 'doc_id': 1, 'python_only': 1}}})
    assert res['status'] == 'success', res
