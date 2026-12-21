"""The domain of a list is applied by the server, from the page that declares it.

`get_page` stamps every source with a domain with where it sits in its page; the
client sends the stamp back with the query, and the server reads the domain
again from its own descriptor. What the client sends as filters can only narrow
it, and a stamp the page does not have, or a query on another table, is refused.
"""
import importlib.util

import pytest
import yaml

import kitebase.utils
from kitebase.app import App
from kitebase.endpoint_db import db_query
from kitebase.endpoint_panels import get_page
from kitebase.errors import Invalid
from kitebase.model_base import Base
from kitebase.plugins import PluginsManager
from kitebase.source import Generator

TABLES = {
    'Partner': {'columns': [
        {'name': 'id', 'type': 'Integer', 'primary_key': True, 'autoincrement': True},
        {'name': 'name', 'type': 'String', 'length': 60},
        {'name': 'role', 'type': 'String', 'length': 1},
        {'name': 'parent_id', 'type': 'Integer'},
    ]},
    'Note': {'columns': [
        {'name': 'id', 'type': 'Integer', 'primary_key': True, 'autoincrement': True},
        {'name': 'text', 'type': 'String', 'length': 60},
    ]},
}

PAGES = {
    'customer_list': {
        'title': 'Customers',
        'content': {'type': 'table', 'source': {
            'model': 'Partner', 'domain': [{'role': ['eq', 'C']}]}},
    },
    # A detail beside its master: the domain names the record that opened it
    'partner_panel': {
        'title': 'Partner',
        'content': {'type': 'tabs', 'tabs': [
            {'title': 'All', 'content': {'type': 'table', 'source': {'model': 'Partner'}}},
            {'title': 'Branches', 'content': {'type': 'table', 'source': {
                'model': 'Partner', 'domain': [{'parent_id': '$trigger.id'}]}}},
        ]},
    },
}

PARTNERS = [  # name, role, parent
    ('Acme', 'C', None), ('Bolt', 'S', None), ('Crane', 'C', None), ('Acme North', 'C', 1),
]


@pytest.fixture(autouse=True)
def fresh_registry():
    yield
    Base.registry.dispose()
    Base.metadata.clear()


@pytest.fixture
def app(tmp_path, monkeypatch):
    plugin = tmp_path / 'plugins' / 'crm'
    plugin.mkdir(parents=True)
    (plugin / 'config.yaml').write_text(yaml.safe_dump({'name': 'crm', 'version': '0.0.1'}), encoding='utf-8')
    (plugin / 'model.yaml').write_text(yaml.safe_dump({'tables': TABLES}), encoding='utf-8')
    (plugin / 'pages.yaml').write_text(yaml.safe_dump({'pages': PAGES}), encoding='utf-8')
    cfg = tmp_path / 'config.yaml'
    cfg.write_text(yaml.safe_dump({'name': 'crm', 'plugins': ['plugins']}), encoding='utf-8')
    monkeypatch.chdir(tmp_path)

    pm = PluginsManager()
    pm.load_config(str(cfg))
    pm.load_plugins()
    instance = App()
    instance.calc_db(pm)
    source = tmp_path / 'model.py'
    Generator(instance).generate(filename=str(source))
    spec = importlib.util.spec_from_file_location('crm_model', source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    instance.initialize_db(f'sqlite:///{tmp_path / "crm.sqlite"}', module, check_schema=False)
    monkeypatch.setattr(kitebase.utils, 'get_app', lambda: instance)

    Partner = instance.find_model_class('Partner')
    with instance.get_session() as session:
        for name, role, parent in PARTNERS:
            session.add(Partner(name=name, role=role, parent_id=parent))
        session.commit()
    return instance


def names(query, **scope):
    if scope:
        query = {**query, 'list_scope': scope}
    rows = db_query({'format': 'records', 'query': {'select': ['name'], **query}})['data']
    return sorted(row['name'] for row in rows)


def stamp(page_id, *path):
    node = get_page({'id': page_id})['data']
    for step in path:
        node = node[step]
    return node['source']['list_scope']


def test_the_stamp_names_the_page_and_the_place(app):
    assert stamp('customer_list', 'content') == 'customer_list:content.source'
    tabs = get_page({'id': 'partner_panel'})['data']['content']['tabs']
    assert 'list_scope' not in tabs[0]['content']['source']
    assert tabs[1]['content']['source']['list_scope'] == 'partner_panel:content.tabs.1.content.source'


def test_the_domain_comes_from_the_page_not_from_the_request(app):
    ref = stamp('customer_list', 'content')
    assert names({'table': 'Partner'}) == ['Acme', 'Acme North', 'Bolt', 'Crane']
    assert names({'table': 'Partner'}, ref=ref) == ['Acme', 'Acme North', 'Crane']


def test_the_filters_narrow_the_domain_and_never_widen_it(app):
    ref = stamp('customer_list', 'content')
    either = {'conditions': ['op', 'or', {'name': ['eq', 'Bolt']}, {'name': ['eq', 'Crane']}]}
    assert names({'table': 'Partner', 'filters': either}, ref=ref) == ['Crane']


def test_the_count_sees_the_domain_too(app):
    ref = stamp('customer_list', 'content')
    result = db_query({'format': 'records', 'count': True,
                       'query': {'table': 'Partner', 'list_scope': {'ref': ref}}})
    assert result['data']['total'] == 3


def test_a_trigger_is_taken_from_the_request_by_name(app):
    tabs = get_page({'id': 'partner_panel'})['data']['content']['tabs']
    ref = tabs[1]['content']['source']['list_scope']
    assert names({'table': 'Partner'}, ref=ref, trigger={'id': 1}) == ['Acme North']
    with pytest.raises(Invalid, match="needs trigger 'id'"):
        names({'table': 'Partner'}, ref=ref)


@pytest.mark.parametrize('ref', [
    'customer_list:content.nowhere',      # a place the page does not have
    'partner_panel:content.tabs.0.content.source',   # a source without a domain
    'nopage:content.source',
    'customer_list',
])
def test_a_stamp_the_page_does_not_have_is_refused(app, ref):
    with pytest.raises(Invalid, match='names no list with a domain'):
        names({'table': 'Partner'}, ref=ref)


def test_a_stamp_on_another_table_is_refused(app):
    ref = stamp('customer_list', 'content')
    with pytest.raises(Invalid, match='is a list of Partner, not of Note'):
        db_query({'format': 'records', 'query': {'table': 'Note', 'list_scope': {'ref': ref}}})


def test_an_export_keeps_the_rows_the_domain_admits(app):
    from kitebase.endpoint_export import export_file
    ref = stamp('customer_list', 'content')
    file = export_file({'format': 'csv', 'ids': [1, 2, 3, 4],
                        'columns': [{'field': 'name', 'title': 'Name'}],
                        'query': {'table': 'Partner', 'list_scope': {'ref': ref}}})
    text = file.content.decode('utf-8') if isinstance(file.content, bytes) else file.content
    assert 'Bolt' not in text
    assert all(name in text for name in ('Acme', 'Crane'))


# -- A command given on the list -------------------------------------------------

@pytest.fixture
def dispatcher(app):
    from kitebase.endpoints import CommandDispatcher, _ENDPOINTS
    _ENDPOINTS['scope_echo'] = lambda params: {'seen': params}
    dispatcher = CommandDispatcher()
    dispatcher.endpoints = dict(_ENDPOINTS)
    yield dispatcher
    _ENDPOINTS.pop('scope_echo', None)


def command(dispatcher, **params):
    return dispatcher.call('scope_echo', {'table': 'Partner', **params})


def test_a_command_gets_its_rows_and_not_the_scope(app, dispatcher):
    ref = stamp('customer_list', 'content')
    result = command(dispatcher, id=1, ids=[1, 3], view_ids=[3, 1, 4], list_scope={'ref': ref})
    assert result['status'] == 'success'
    assert result['data']['seen'] == {'table': 'Partner', 'id': 1, 'ids': [1, 3],
                                      'view_ids': [3, 1, 4]}


def test_a_row_outside_the_domain_refuses_the_whole_command(app, dispatcher):
    ref = stamp('customer_list', 'content')
    result = command(dispatcher, ids=[1, 2, 3], list_scope={'ref': ref})   # 2 is a supplier
    assert result['code'] == 400
    assert '1 of the 3 rows are not in this list' in result['message']


def test_a_row_that_does_not_exist_is_outside_too(app, dispatcher):
    ref = stamp('customer_list', 'content')
    result = command(dispatcher, id=99, list_scope={'ref': ref})
    assert 'The row is not in this list' in result['message']


def test_the_trigger_of_a_detail_list_holds_for_its_commands(app, dispatcher):
    tabs = get_page({'id': 'partner_panel'})['data']['content']['tabs']
    ref = tabs[1]['content']['source']['list_scope']
    assert command(dispatcher, ids=[4], list_scope={'ref': ref, 'trigger': {'id': 1}})['status'] == 'success'
    assert command(dispatcher, ids=[4], list_scope={'ref': ref, 'trigger': {'id': 3}})['code'] == 400


def test_without_a_scope_nothing_is_checked(app, dispatcher):
    assert command(dispatcher, ids=[2])['data']['seen']['ids'] == [2]


def test_a_command_without_rows_runs_with_its_scope_checked(app, dispatcher):
    ref = stamp('customer_list', 'content')
    assert command(dispatcher, list_scope={'ref': ref})['status'] == 'success'
    assert command(dispatcher, list_scope={'ref': 'customer_list:content.nowhere'})['code'] == 400
