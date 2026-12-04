"""A table that is a tree: `tree: parent_id`, the `under` filter, no loops.

The bench is a small classification and the things it classifies:

    Paper            Office
      Coated           Pens
        Gloss
      Uncoated

and a product under each leaf, plus one with no category.
"""
import importlib.util

import pytest
import yaml

import kitebase.trees
import kitebase.utils
from kitebase.app import App
from kitebase.trees import diagnose
from kitebase.endpoint_db import db_operations, db_query
from kitebase.errors import Invalid
from kitebase.model_base import Base
from kitebase.plugins import PluginsManager
from kitebase.source import Generator


def pk():
    return {'name': 'id', 'type': 'Integer', 'primary_key': True, 'autoincrement': True}


def tables(tree='parent_id'):
    return {
        'Category': {
            'name': 'categories',
            **({'tree': tree} if tree else {}),
            'columns': [pk(), {'name': 'name', 'type': 'String', 'length': 60},
                        {'name': 'parent_id', 'type': 'Integer', 'nullable': True,
                         'foreign_key': {'target': 'Category.id'}}],
        },
        'Item': {
            'name': 'items',
            'columns': [pk(), {'name': 'name', 'type': 'String', 'length': 60},
                        {'name': 'category_id', 'type': 'Integer', 'nullable': True,
                         'index': True, 'foreign_key': {'target': 'Category.id'}}],
        },
    }


@pytest.fixture(autouse=True)
def fresh_registry():
    yield
    Base.registry.dispose()
    Base.metadata.clear()


def make_app(tmp_path, monkeypatch, declared):
    plugin = tmp_path / 'plugins' / 'bench'
    plugin.mkdir(parents=True)
    (plugin / 'config.yaml').write_text(yaml.safe_dump({'name': 'bench', 'version': '0.0.1'}), encoding='utf-8')
    (plugin / 'model.yaml').write_text(yaml.safe_dump({'tables': declared}), encoding='utf-8')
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
    spec = importlib.util.spec_from_file_location('bench_model', source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    instance.initialize_db(f'sqlite:///{tmp_path / "bench.sqlite"}', module, check_schema=False)
    monkeypatch.setattr(kitebase.utils, 'get_app', lambda: instance)
    return instance, pm


@pytest.fixture
def app(tmp_path, monkeypatch):
    return make_app(tmp_path, monkeypatch, tables())[0]


def insert(app, model_name, **values):
    model_class = app.find_model_class(model_name)
    with app.get_session() as session:
        obj = model_class(**values)
        session.add(obj)
        session.commit()
        return obj.id


@pytest.fixture
def shelf(app):
    c = {}
    c['paper'] = insert(app, 'Category', name='Paper')
    c['coated'] = insert(app, 'Category', name='Coated', parent_id=c['paper'])
    c['gloss'] = insert(app, 'Category', name='Gloss', parent_id=c['coated'])
    c['uncoated'] = insert(app, 'Category', name='Uncoated', parent_id=c['paper'])
    c['office'] = insert(app, 'Category', name='Office')
    c['pens'] = insert(app, 'Category', name='Pens', parent_id=c['office'])
    for name, cat in (('gloss sheet', 'gloss'), ('coated sheet', 'coated'),
                      ('plain sheet', 'uncoated'), ('ballpoint', 'pens')):
        insert(app, 'Item', name=name, category_id=c[cat])
    insert(app, 'Item', name='loose')
    return c


def ok(result):
    assert result['status'] == 'success', result.get('message')
    return result['data']


def names(table, condition):
    rows = ok(db_query({'format': 'records', 'query': {
        'table': table, 'select': ['name'], 'order_by': ['id'],
        'filters': {'conditions': [condition]}}}))
    return [r['name'] for r in rows]


# ── under ─────────────────────────────────────────────────────────────────────

def test_a_foreign_key_to_a_tree_filters_by_subtree(app, shelf):
    assert names('Item', {'category_id': ['under', shelf['paper']]}) == \
        ['gloss sheet', 'coated sheet', 'plain sheet']
    assert names('Item', {'category_id': ['under', shelf['coated']]}) == \
        ['gloss sheet', 'coated sheet']


def test_a_leaf_is_its_own_subtree(app, shelf):
    assert names('Item', {'category_id': ['under', shelf['gloss']]}) == ['gloss sheet']


def test_several_nodes_match_any_of_them(app, shelf):
    assert names('Item', {'category_id': ['under', [shelf['gloss'], shelf['office']]]}) == \
        ['gloss sheet', 'ballpoint']


def test_an_empty_list_matches_nothing(app, shelf):
    assert names('Item', {'category_id': ['under', []]}) == []


def test_the_tree_filters_itself_by_its_key(app, shelf):
    assert names('Category', {'id': ['under', shelf['paper']]}) == \
        ['Paper', 'Coated', 'Gloss', 'Uncoated']


def test_under_goes_through_a_relationship_path(app, shelf):
    """The verbose form, and a key typed as text, mean the same."""
    assert names('Item', {'table': 'Item', 'column': 'category_id', 'op': 'under',
                          'value': str(shelf['office'])}) == ['ballpoint']


def test_under_on_a_column_that_is_not_a_tree_key_is_refused(app, shelf):
    with pytest.raises(Invalid, match="'under' operator applies to a key of a tree"):
        db_query({'format': 'records', 'query': {
            'table': 'Item', 'select': ['name'],
            'filters': {'conditions': [{'name': ['under', 'x']}]}}})


def test_a_registered_strategy_takes_the_place_of_the_cte(app, shelf):
    """What "under" stands for belongs to the table: here, the node alone."""
    from sqlalchemy import select
    kitebase.trees.register_expansion(
        'Category', lambda model, keys: select(model.id).where(model.id.in_(keys)))
    try:
        assert names('Item', {'category_id': ['under', shelf['paper']]}) == []
    finally:
        kitebase.trees._EXPANSIONS._entries.pop('Category', None)
        kitebase.trees._EXPANSIONS._owners.pop('Category', None)


# ── no loops ──────────────────────────────────────────────────────────────────

def move(node, parent):
    return db_operations({'table': 'Category', 'method': 'update', 'id': node,
                          'data': {'parent_id': parent}})


def test_a_node_moves_to_another_branch(app, shelf):
    ok(move(shelf['coated'], shelf['office']))
    assert names('Item', {'category_id': ['under', shelf['office']]}) == \
        ['gloss sheet', 'coated sheet', 'ballpoint']


def test_a_node_is_not_placed_under_itself(app, shelf):
    result = move(shelf['coated'], shelf['coated'])
    assert result['status'] == 'error' and 'descendants' in result['message']


def test_a_node_is_not_placed_under_its_descendant(app, shelf):
    result = move(shelf['paper'], shelf['gloss'])
    assert result['status'] == 'error' and 'descendants' in result['message']


def test_a_node_goes_back_to_the_root(app, shelf):
    ok(move(shelf['coated'], None))
    assert names('Category', {'id': ['under', shelf['paper']]}) == ['Paper', 'Uncoated']


# ── declaration ───────────────────────────────────────────────────────────────

def test_the_client_is_told(app):
    schema = app.get_table_schema()
    assert schema['Category']['tree'] == 'parent_id'
    assert 'tree' not in schema['Item']


def test_a_tree_without_a_parent_key_is_an_error(tmp_path, monkeypatch):
    app, pm = make_app(tmp_path, monkeypatch, tables(tree='name'))
    issues = [i for i in diagnose(app) if i['code'] == 'tree-parent']
    assert len(issues) == 1 and issues[0]['severity'] == 'error'
