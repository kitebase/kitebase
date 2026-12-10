"""
The form a record opens on, decided by its type (`form_from`), and the step
before a new record (`on_new`): pages.resolve_form, get_page, the proposal's
`row` and `page`, run_form and run_forms, the checks.
"""
import importlib.util

import pytest
import yaml

import kitebase.utils
from kitebase import flow
from kitebase.app import App
from kitebase.diagnostics import run_checks
from kitebase.endpoints import CommandDispatcher, endpoint
from kitebase.errors import NotFound
from kitebase.model_base import Base
from kitebase.pages import resolve_form
from kitebase.plugins import PluginsManager
from kitebase.source import Generator

TABLES = {
    # The type of a note, which names the form its notes open on
    'Kind': {
        'name': 'kinds',
        'columns': [
            {'name': 'id', 'type': 'Integer', 'primary_key': True, 'autoincrement': True},
            {'name': 'name', 'type': 'String', 'length': 40},
            {'name': 'form', 'type': 'String', 'length': 60, 'nullable': True},
        ],
    },
    'Note': {
        'name': 'notes',
        'columns': [
            {'name': 'id', 'type': 'Integer', 'primary_key': True, 'autoincrement': True},
            {'name': 'title', 'type': 'String', 'length': 120, 'nullable': True},
            {'name': 'stamp', 'type': 'String', 'length': 60, 'nullable': True},
            {'name': 'kind_id', 'type': 'Integer', 'nullable': True,
             'foreign_key': {'target': 'Kind.id'}},
        ],
    },
}

PAGES = {
    'note_form': {'content': {
        'type': 'form', 'source': {'model': 'Note'},
        'form_from': 'kind_id.form',
        'on_new': {'layout': [{'name': 'kind_id'}]},
        'layout': [{'name': 'title'}, {'name': 'kind_id'}],
    }},
    # The form of the special kind: a phase whose judge stamps the note
    'note_special_form': {'content': {
        'type': 'form', 'source': {'model': 'Note'},
        'layout': [{'id': 'head', 'type': 'section',
                    'columns': [{'id': 'c', 'fields': [{'name': 'title'}, {'name': 'kind_id'}]}]}],
        'phases': [{'id': 'head', 'nodes': ['head'], 'next': {'endpoint': 'test_note_stamp'}}],
    }},
    # A new note made by a proposal, which may name the form itself
    'note_proposed': {'content': {
        'type': 'form', 'source': {'model': 'Note'},
        'form_from': 'kind_id.form',
        'on_new': {'endpoint': 'test_note_new'},
        'layout': [{'name': 'title'}, {'name': 'kind_id'}],
    }},
    # What the checks refuse
    'bad_not_fk': {'content': {
        'type': 'form', 'source': {'model': 'Note'}, 'form_from': 'title.form',
        'layout': [{'name': 'title'}],
    }},
    'bad_column': {'content': {
        'type': 'form', 'source': {'model': 'Note'}, 'form_from': 'kind_id.nothing',
        'layout': [{'name': 'title'}],
    }},
    'bad_rows_change': {'content': {
        'type': 'form', 'source': {'model': 'Kind'},
        'layout': [{'name': 'name'},
                   {'type': 'collection', 'id': 'notes', 'model': 'Note', 'fk': 'kind_id',
                    'on_rows_change': {'endpoint': 'test_nobody_totals'}}],
    }},
    'bad_on_new': {'content': {
        'type': 'form', 'source': {'model': 'Note'},
        'on_new': {'endpoint': 'test_nobody',
                   'layout': [{'type': 'collection', 'id': 'rows', 'model': 'Note', 'fk': 'kind_id'}]},
        'layout': [{'name': 'title'}],
    }},
}


@pytest.fixture(autouse=True)
def fresh_registry():
    yield
    Base.registry.dispose()
    Base.metadata.clear()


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
    spec = importlib.util.spec_from_file_location('form_from_model', source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    instance.initialize_db(f'sqlite:///{tmp_path / "bench.sqlite"}', module, check_schema=False)
    monkeypatch.setattr(kitebase.utils, 'get_app', lambda: instance)

    with instance.get_session() as session:
        Kind, Note = instance.models['Kind'], instance.models['Note']
        session.add_all([Kind(name='plain'), Kind(name='special', form='note_special_form'),
                         Kind(name='broken', form='note_missing')])
        session.flush()
        session.add_all([Note(title='a', kind_id=1), Note(title='b', kind_id=2), Note(title='c')])
        session.commit()
    return instance


PLAIN, SPECIAL, BROKEN = 1, 2, 3


def send(operation, parameters):
    return CommandDispatcher().send({'operation': operation, 'parameters': parameters})


def stamping():
    @endpoint('test_note_stamp')
    @flow.proposal('Note')
    def note_stamp(ctx):
        ctx.record['stamp'] = 'special'


def notes(app):
    with app.get_session() as session:
        Note = app.models['Note']
        return [(n.title, n.stamp, n.kind_id) for n in session.query(Note).order_by(Note.id)][3:]


# ── The form a record opens on ──────────────────────────────────────────────

def test_a_record_opens_on_the_form_its_type_names(app):
    assert resolve_form(app, 'note_form', record_id=2) == 'note_special_form'


def test_a_type_without_a_form_and_a_record_without_a_type_keep_the_form(app):
    assert resolve_form(app, 'note_form', record_id=1) == 'note_form'
    assert resolve_form(app, 'note_form', record_id=3) == 'note_form'


def test_a_record_being_created_is_resolved_on_its_values(app):
    assert resolve_form(app, 'note_form', values={'kind_id': SPECIAL}) == 'note_special_form'
    assert resolve_form(app, 'note_form', values={'kind_id': None}) == 'note_form'


def test_a_form_without_form_from_is_never_redirected(app):
    # A face asked for by name stays that face, whatever the record's type
    assert resolve_form(app, 'note_special_form', record_id=1) == 'note_special_form'


def test_a_type_naming_a_form_that_does_not_exist_says_so(app):
    with pytest.raises(NotFound, match="note_missing"):
        resolve_form(app, 'note_form', values={'kind_id': BROKEN})


def test_get_page_answers_with_the_resolved_form_and_its_id(app):
    res = send('get_page', {'id': 'note_form', 'record': 2})
    assert res['status'] == 'success'
    assert res['data']['id'] == 'note_special_form'
    assert res['data']['content'].get('phases')

    res = send('get_page', {'id': 'note_form', 'values': {'kind_id': PLAIN}})
    assert res['data']['id'] == 'note_form'
    # The step's fields are completed from their columns, as the form's are
    step = res['data']['content']['on_new']['layout']
    assert [f['name'] for f in step] == ['kind_id']
    assert step[0]['foreign_key']['target'] == 'Kind'


def test_get_page_without_a_record_is_the_page_asked(app):
    res = send('get_page', {'id': 'note_form'})
    assert res['status'] == 'success'
    assert 'id' not in res['data']


# ── The proposal of a new record ────────────────────────────────────────────

def test_the_proposal_sees_the_row_of_the_list_and_may_name_the_form(app):
    @endpoint('test_note_new')
    @flow.proposal('Note')
    def note_new(ctx):
        ctx.record['title'] = f"like {ctx.row['title']}"
        ctx.page = 'note_special_form'

    res = send('test_note_new', {'tree': {'id': -1, 'values': {'kind_id': PLAIN}},
                                 'scope': {'row': {'id': 1, 'title': 'a'}}})

    assert res['status'] == 'success'
    assert res['data'] == {'values': {'title': 'like a'}, 'page': 'note_special_form'}


# ── run_form: the batch writes as the form ──────────────────────────────────

def test_run_form_goes_on_the_form_the_type_names_and_runs_its_phases(app):
    stamping()

    result = flow.run_form('note_form', {'values': {'title': 'd', 'kind_id': SPECIAL}})

    assert result['status'] == 'success'
    assert notes(app) == [('d', 'special', SPECIAL)]


def test_run_form_on_a_plain_type_stays_on_the_form(app):
    stamping()

    flow.run_form('note_form', {'values': {'title': 'd', 'kind_id': PLAIN}})

    assert notes(app) == [('d', None, PLAIN)]


def test_run_form_lets_the_proposal_of_on_new_name_the_form(app):
    stamping()

    @endpoint('test_note_new')
    @flow.proposal('Note')
    def note_new(ctx):
        ctx.page = 'note_special_form'

    flow.run_form('note_proposed', {'values': {'title': 'd', 'kind_id': PLAIN}})

    assert notes(app) == [('d', 'special', PLAIN)]


def test_run_forms_refuses_documents_that_go_on_another_form(app):
    stamping()

    result = flow.run_forms('note_form', [{'values': {'title': 'd', 'kind_id': PLAIN}},
                                          {'values': {'title': 'e', 'kind_id': SPECIAL}}])

    assert result['status'] == 'error'
    assert result['message'].startswith('#2:')
    assert 'note_special_form' in result['message']
    assert notes(app) == []


# ── The checks ──────────────────────────────────────────────────────────────

def codes(app, page):
    return {i['code'] for i in run_checks(app) if f'pages.{page}.' in i['path']}


def test_check_wants_form_from_to_start_from_a_foreign_key(app):
    assert 'form-from-not-fk' in codes(app, 'bad_not_fk')


def test_check_wants_form_from_to_name_a_column_of_the_type(app):
    assert 'form-from-column' in codes(app, 'bad_column')


def test_check_wants_on_new_to_ask_fields_through_a_registered_endpoint(app):
    assert {'on-new-endpoint-unknown', 'on-new-collection'} <= codes(app, 'bad_on_new')


def test_check_accepts_the_good_pages(app):
    stamping()

    @endpoint('test_note_new')
    @flow.proposal('Note')
    def note_new(ctx):
        pass

    for page in ('note_form', 'note_special_form', 'note_proposed'):
        assert not {c for c in codes(app, page) if c.startswith(('form-from', 'on-new'))}


def test_check_wants_the_endpoint_of_on_rows_change_registered(app):
    assert 'rows-change-endpoint-unknown' in codes(app, 'bad_rows_change')
