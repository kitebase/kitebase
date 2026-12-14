"""The `acl` plugin of the commons: roles declared in YAML, answered at every port.

The bench is an app that includes `acl` from the shared plugins and a plugin of
its own with a library and its `acl.yaml`. Nothing else is called: including
the plugin is what turns access control on, and the tests below go through the
dispatcher with the context a token would carry.
"""
import importlib.util
import sys
from pathlib import Path

import jwt
import pytest
import yaml

import kitebase.context
import kitebase.utils
from kitebase import access, server_utils, tokens
from kitebase.app import App
from kitebase.model_base import Base
from kitebase.endpoints import _ACCESS, _ENDPOINTS, CommandDispatcher, endpoint
from kitebase.plugins import PluginsManager
from kitebase.source import Generator

COMMONS = Path(__file__).resolve().parent.parent.parent / 'commons' / 'plugins'
if not (COMMONS / 'acl').is_dir():
    pytest.skip(f'needs the kitebase-commons checkout at {COMMONS}', allow_module_level=True)

TABLES = {
    'Book': {
        'name': 'books',
        'columns': [
            {'name': 'id', 'type': 'Integer', 'primary_key': True, 'autoincrement': True},
            {'name': 'title', 'type': 'String', 'length': 120},
        ],
    },
    'Loan': {
        'name': 'loans',
        'columns': [
            {'name': 'id', 'type': 'Integer', 'primary_key': True, 'autoincrement': True},
            {'name': 'book_id', 'type': 'Integer', 'foreign_key': {'target': 'Book.id'}},
            {'name': 'member_id', 'type': 'Integer'},
            {'name': 'state', 'type': 'String', 'length': 10},
        ],
    },
}

ACL = {
    'permissions': {'library.renew': {'label': 'Renew a loan'}},
    'roles': {
        'library.member': {'label': 'Member', 'grants': ['Book.read', 'Loan.read']},
        'library.librarian': {
            'label': 'Librarian',
            'implies': ['library.member'],
            'grants': [{'Book': ['create', 'update']}, 'Loan.*', 'library.renew'],
        },
        'library.desk': {
            'label': 'Desk',
            'grants': ['Loan.read', '*.label', '-User.label'],
        },
        'library.office': {'label': 'Office', 'grants': ['*.label']},
        'library.archive': {'label': 'Archive', 'grants': ['Loan.read', 'Shelf.read', '*.lable']},
        # record rules: a reader sees, opens and writes only their own loans
        'library.reader': {'label': 'Reader', 'grants': [
            'Book.read',
            {'Loan.read': {'where': {'member_id': '$ctx.id'}}},
            {'Loan.create': {'where': {'member_id': '$ctx.id'}}},
            {'Loan.update': {'where': {'member_id': '$ctx.id', 'state': 'draft'}}},
            {'Loan.delete': {'where': {'book.title': 'Palomar'}}},
        ]},
        'library.closed': {'label': 'Closed loans', 'grants': [
            'Book.read',
            {'Loan.read': {'where': {'state': 'closed'}}}]},
        'library.branch': {'label': 'Branch', 'grants': [
            'Book.read',
            {'Loan.read': {'where': {'member_id': '$ctx.branch_id'}}}]},
    },
}

PAGES = {
    'loan_form': {'content': {
        'type': 'form', 'source': {'model': 'Loan'},
        'layout': [{'name': 'member_id'}, {'name': 'state'}],
    }},
    'loan_list': {'content': {
        'type': 'table', 'source': {'model': 'Loan'},
        'columns': [{'field': 'id'}, {'field': 'Book.title as title'}],
    }},
    # the side panel goes to whoever cannot read Book: the loan alone is read
    'loan_detail': {
        'content': {'type': 'form', 'source': {'model': 'Loan'}, 'layout': [{'name': 'state'}]},
        'panels': [{'id': 'book', 'type': 'table', 'source': {'model': 'Book'},
                    'columns': [{'field': 'Book.title'}]}],
    },
}


@pytest.fixture
def app(tmp_path, monkeypatch):
    plugin = tmp_path / 'plugins' / 'library'
    plugin.mkdir(parents=True)
    (plugin / 'config.yaml').write_text(yaml.safe_dump(
        {'name': 'library', 'version': '0.0.1', 'depends_on': ['acl']}), encoding='utf-8')
    (plugin / 'model.yaml').write_text(yaml.safe_dump({'tables': TABLES}), encoding='utf-8')
    (plugin / 'acl.yaml').write_text(yaml.safe_dump(ACL), encoding='utf-8')
    (plugin / 'pages.yaml').write_text(yaml.safe_dump({'pages': PAGES}), encoding='utf-8')

    cfg = tmp_path / 'config.yaml'
    cfg.write_text(yaml.safe_dump({
        'name': 'library',
        'plugins': [{'path': str(COMMONS), 'include': ['acl']}, 'plugins'],
        'acl': {'endpoints': {'library.renew': 'library.renew'}},
    }), encoding='utf-8')
    monkeypatch.chdir(tmp_path)

    # Registries a plugin module fills once per process: put back what the
    # first load did, and take it away after, for the tests that follow.
    fields = tokens._CONTEXT_FIELDS.snapshot()
    loaded = sys.modules.get('acl.guard')
    if loaded is not None:
        access.GUARD.set(loaded.GUARD, replace=True)
        for field in ('roles', 'is_admin', 'acl_exceptions'):
            server_utils.add_context_field(field, owner='acl.guard')

    pm = PluginsManager()
    pm.load_config(str(cfg))
    pm.load_plugins()
    instance = App()
    monkeypatch.setattr(kitebase.utils, 'get_app', lambda: instance)
    # what a model asks for its definition (secret columns, groups), as in an app
    monkeypatch.setattr(Base, '__kitebase_app__', instance)
    instance.calc_db(pm)

    source = tmp_path / 'model.py'
    Generator(instance).generate(filename=str(source))
    spec = importlib.util.spec_from_file_location('acl_bench_model', source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    instance.initialize_db(f'sqlite:///{tmp_path / "bench.sqlite"}', module, check_schema=False)

    with instance.get_session() as session:
        User = instance.models['User']
        for name, roles, admin in [('ada', ['library.member'], False),
                                   ('bea', ['library.librarian'], False),
                                   ('cy', [], False),
                                   ('root', [], True)]:
            session.add(User(username=name, password='pw', name=name, roles=roles,
                             email=f'{name}@example.com',
                             is_admin=admin, is_active=True))
        session.add(instance.models['Book'](title='Palomar'))
        session.commit()

    yield instance

    Base.registry.dispose()
    Base.metadata.clear()
    access.GUARD.reset()
    tokens._CONTEXT_FIELDS.restore(fields)


def as_user(operation, parameters, roles=(), is_admin=False, exceptions=()):
    return CommandDispatcher().send({
        'operation': operation, 'parameters': parameters,
        'context': {'id': 1, 'username': 'x', 'roles': list(roles), 'is_admin': is_admin,
                    'acl_exceptions': list(exceptions)}})


MEMBER = ['library.member']
LIBRARIAN = ['library.librarian']
DESK = ['library.desk']


# ── Roles into permissions ───────────────────────────────────────────────────

def test_a_role_gives_what_it_implies(app):
    guard = access.GUARD.get()
    assert guard.permissions(LIBRARIAN) >= {'Book.read', 'Loan.read', 'Book.create',
                                            'Book.update', 'Loan.*', 'library.renew'}
    assert 'Book.delete' not in guard.permissions(LIBRARIAN)


def test_a_cycle_stops_the_start(app):
    acl_guard = sys.modules['acl.guard']
    with pytest.raises(ValueError, match='cycle'):
        acl_guard.resolve_roles({'a': {'implies': ['b']}, 'b': {'implies': ['a']}})


@pytest.mark.parametrize('grant, message', [
    ({'Loan.*': {'where': {'id': 1}}}, 'cannot take a condition'),
    ({'Loan.label': {'where': {'id': 1}}}, 'cannot take a condition'),
    ({'library.renew': {'where': {'id': 1}}}, 'cannot take a condition'),
    ({'Loan.read': {'where': {}}}, 'needs a `where`'),
    ({'Loan.read': {'where': {'id': 1}, 'when': 'x'}}, 'takes only `where`'),
])
def test_a_condition_goes_only_on_a_row_action(app, grant, message):
    acl_guard = sys.modules['acl.guard']
    with pytest.raises(ValueError, match=message):
        acl_guard.resolve_roles({'a': {'grants': [grant]}})


# ── At the ports ─────────────────────────────────────────────────────────────

def test_a_member_reads_and_does_not_write(app):
    assert as_user('query', {'query': {'table': 'Book'}}, MEMBER)['status'] == 'success'
    assert as_user('db', {'table': 'Book', 'method': 'create',
                          'data': {'title': 'x'}}, MEMBER)['code'] == 403


def test_a_librarian_writes_what_the_role_grants(app):
    assert as_user('db', {'table': 'Book', 'method': 'create',
                          'data': {'title': 'Le città invisibili'}}, LIBRARIAN)['status'] == 'success'
    assert as_user('db', {'table': 'Book', 'method': 'delete', 'id': 1}, LIBRARIAN)['code'] == 403


def test_a_wildcard_covers_every_action(app):
    assert as_user('db', {'table': 'Loan', 'method': 'create',
                          'data': {'book_id': 1}}, LIBRARIAN)['status'] == 'success'


def test_no_role_no_table(app):
    assert as_user('query', {'query': {'table': 'Book'}})['code'] == 403


def test_a_table_no_role_reaches_is_closed(app):
    """`User` is in no role: only the administrator reads it."""
    assert as_user('query', {'query': {'table': 'User'}}, LIBRARIAN)['code'] == 403
    assert as_user('query', {'query': {'table': 'User'}}, is_admin=True)['status'] == 'success'


# ── The label ────────────────────────────────────────────────────────────────

LOAN_WITH_TITLE = {'query': {
    'table': 'Loan', 'select': ['Loan.id', 'Book.title'],
    'joins': [{'Book': 'Book.id = Loan.book_id'}]}}


def test_a_wildcard_label_shows_every_reference(app):
    as_user('db', {'table': 'Loan', 'method': 'create', 'data': {'book_id': 1}}, LIBRARIAN)
    result = as_user('query', LOAN_WITH_TITLE, DESK)

    assert result['status'] == 'success'
    assert result['data'][1] == [[1, 'Palomar']]


def test_the_label_does_not_open_the_record(app):
    assert as_user('db', {'table': 'Book', 'method': 'get', 'id': 1}, DESK)['code'] == 403


def test_a_denial_in_the_role_wins_over_its_wildcard(app):
    users = {'query': {'table': 'User', 'select': ['id', 'name']}}
    assert as_user('query', users, DESK)['code'] == 403
    assert as_user('query', users, ['library.office'])['status'] == 'success'


def test_a_denial_does_not_reach_another_role(app):
    users = {'query': {'table': 'User', 'select': ['id', 'name']}}
    assert as_user('query', users, DESK + ['library.office'])['status'] == 'success'


def test_an_authenticated_endpoint_needs_no_role(app):
    assert as_user('get_server_config', {})['status'] == 'success'


# ── Endpoints without access ─────────────────────────────────────────────────

@pytest.fixture
def plugin_endpoints():
    @endpoint('library.renew')
    def renew(params):
        return {'renewed': True}

    @endpoint('library.silent')
    def silent(params):
        return {}

    yield
    for name in ('library.renew', 'library.silent'):
        _ENDPOINTS.pop(name, None)
        _ACCESS.pop(name, None)


def test_an_undeclared_endpoint_is_closed(app, plugin_endpoints):
    assert as_user('library.silent', {}, LIBRARIAN)['code'] == 403
    assert as_user('library.silent', {}, is_admin=True)['status'] == 'success'


def test_the_app_config_opens_an_undeclared_endpoint(app, plugin_endpoints):
    assert as_user('library.renew', {}, LIBRARIAN)['status'] == 'success'
    assert as_user('library.renew', {}, MEMBER)['code'] == 403


# ── Assigning roles ──────────────────────────────────────────────────────────

def test_the_catalogue_lists_the_roles_with_what_they_imply(app):
    result = as_user('acl_roles', {}, is_admin=True)

    roles = {r['value']: r for r in result['data']}
    assert roles['library.librarian'] == {
        'value': 'library.librarian', 'label': 'Librarian',
        'group': 'library', 'implies': ['library.member']}
    assert roles['library.member']['implies'] == []


def test_the_catalogue_is_for_who_reads_the_users(app):
    assert as_user('acl_roles', {}, LIBRARIAN)['code'] == 403


def _effective(roles, **extra):
    data = as_user('acl_effective', {'roles': roles, **extra}, is_admin=True)['data']
    return {t['name']: t['actions'] for t in data['tables']}, data


def test_the_effective_access_names_the_role_that_gives_it(app):
    tables, data = _effective(LIBRARIAN + DESK + ['library.nobody'])

    assert tables['Book']['create'] == {'ok': True, 'by': ['Librarian'], 'denied_by': [],
                                        'forced': None}
    assert tables['Book']['read']['by'] == ['Librarian']     # through `implies`
    assert tables['Book']['delete']['ok'] is False
    assert data['unknown'] == ['library.nobody']
    renew = next(p for p in data['permissions'] if p['code'] == 'library.renew')
    assert renew['label'] == 'Renew a loan' and renew['by'] == ['Librarian']


def test_the_effective_access_shows_a_denial_and_where_it_is(app):
    tables, _data = _effective(DESK)

    assert tables['User']['label'] == {'ok': False, 'by': [], 'denied_by': ['Desk'],
                                       'forced': None}
    assert tables['Book']['label']['by'] == ['Desk']


def test_the_administrator_has_everything(app):
    tables, _data = _effective([], is_admin=True)

    assert all(a['ok'] for t in tables.values() for a in t.values())


# ── Exceptions for one user ──────────────────────────────────────────────────

def test_an_exception_grants_what_no_role_gives(app):
    create = {'table': 'Book', 'method': 'create', 'data': {'title': 'x'}}
    assert as_user('db', create, MEMBER)['code'] == 403
    assert as_user('db', create, MEMBER, exceptions=['+Book.create'])['status'] == 'success'


def test_an_exception_denies_what_a_role_gives_and_wins(app):
    query = {'query': {'table': 'Book'}}
    assert as_user('query', query, LIBRARIAN, exceptions=['-Book.read'])['code'] == 403
    assert as_user('query', query, LIBRARIAN,
                   exceptions=['+Book.read', '-Book.read'])['code'] == 403


def test_the_effective_access_shows_the_exceptions(app):
    tables, data = _effective(MEMBER, exceptions=['+Book.create', '-Loan.read'])

    assert tables['Book']['create'] == {'ok': True, 'by': [], 'denied_by': [], 'forced': '+'}
    assert tables['Loan']['read'] == {'ok': False, 'by': ['Member'], 'denied_by': [],
                                      'forced': '-'}


def test_the_effective_access_names_the_pages_a_user_cannot_read(app):
    _tables, data = _effective(['library.archive'], exceptions=['-Book.label'])

    assert data['problems'] == [{'page': 'loan_list', 'title': None,
                                 'what': 'Book.title', 'grant': 'Book.read or Book.label'}]


def _set_exceptions(exceptions):
    return as_user('db', {'table': 'User', 'method': 'update', 'id': 1,
                          'data': {'acl_exceptions': exceptions}}, is_admin=True)


def test_exceptions_are_signed_permissions_that_exist(app):
    assert _set_exceptions(['+Book.create', '-Loan.*', '+*.label'])['status'] == 'success'
    result = _set_exceptions(['Book.create', '+Book.publish'])
    assert result['status'] == 'error'
    assert 'Book.create' in str(result) and '+Book.publish' in str(result)


def _set_roles(roles):
    return as_user('db', {'table': 'User', 'method': 'update', 'id': 1,
                          'data': {'roles': roles}}, is_admin=True)


def test_declared_roles_are_saved(app):
    assert _set_roles(['library.member', 'library.desk'])['status'] == 'success'


def test_an_unknown_role_is_named_and_nothing_is_saved(app):
    result = _set_roles(['library.member', 'library.membr'])

    assert result['status'] == 'error'
    assert 'library.membr' in str(result)
    with app.get_session() as session:
        assert session.get(app.models['User'], 1).roles == MEMBER


def test_roles_are_a_list_of_codes(app):
    assert _set_roles('library.member')['status'] == 'error'
    assert _set_roles([1, 2])['status'] == 'error'


# ── The token ────────────────────────────────────────────────────────────────

def test_the_login_puts_the_exceptions_in_the_token(app):
    _set_user(app, 'bea', acl_exceptions=['+Book.delete'])
    auth = server_utils.AuthMiddleware(app.plugins.config, 'secret')
    token = auth.login(app.dispatcher, {'username': 'bea', 'password': 'pw'})['data']['token']

    assert jwt.decode(token, 'secret', algorithms=['HS256'])['acl_exceptions'] == ['+Book.delete']


def test_the_login_puts_the_roles_in_the_token(app):
    auth = server_utils.AuthMiddleware(app.plugins.config, 'secret')
    result = auth.login(app.dispatcher, {'username': 'bea', 'password': 'pw'})

    payload = jwt.decode(result['data']['token'], 'secret', algorithms=['HS256'])
    assert payload['roles'] == LIBRARIAN
    assert payload['is_admin'] is False
    assert payload['src'] == 'login'


def test_check_reads_the_roles_without_complaint(app):
    from kitebase.diagnostics import run_checks
    noise = [i for i in run_checks(app)
             if str(i.get('path', '')).startswith(('roles', 'permissions'))
             and not i['code'].startswith('acl-')]
    assert noise == [], noise


def acl_issues(app, code):
    from kitebase.diagnostics import run_checks
    return {i['path']: i['message'] for i in run_checks(app) if i['code'] == code}


def test_check_names_a_grant_nothing_declares(app):
    found = acl_issues(app, 'acl-grant-unknown')
    assert set(found) == {'roles.library.archive'}
    assert {"'Shelf.read'" in m or "'*.lable'" in m for m in found.values()} == {True}


def test_check_names_a_table_no_role_reads(app):
    assert acl_issues(app, 'acl-table-closed') == {}     # `*.label` reaches them all

    guard = access.GUARD.get()
    roles = guard.roles
    guard.roles = sys.modules['acl.guard'].resolve_roles(
        {'a': {'grants': ['Book.read']}, 'b': {'grants': ['Loan.label']}})
    try:
        assert set(acl_issues(app, 'acl-table-closed')) == {'tables.User'}
    finally:
        guard.roles = roles


def test_check_names_an_endpoint_without_access(app, plugin_endpoints):
    found = acl_issues(app, 'acl-endpoint-undeclared')
    assert 'endpoints.library.silent' in found
    assert 'endpoints.library.renew' not in found      # assigned by the app's config


def test_check_names_a_page_a_role_opens_and_cannot_read(app):
    found = acl_issues(app, 'acl-page-unreadable')
    assert list(found) == ['pages.loan_list']
    assert "'library.archive'" in found['pages.loan_list']


def test_check_leaves_out_a_role_that_does_not_use_the_client(app, monkeypatch):
    roles = app.plugins.data['roles']
    monkeypatch.setitem(roles, 'library.archive', {**roles['library.archive'], 'client': False})
    assert acl_issues(app, 'acl-page-unreadable') == {}


def test_check_judges_a_page_as_the_role_receives_it(app):
    # library.archive opens loan_detail without Book.read: get_page takes the
    # panel on Book out, so nothing of the page answers 403
    guard = sys.modules['acl.guard']
    archive = guard.GUARD.roles['library.archive']
    assert not guard.granted('Book.read', archive)
    pages = [p['page'] for p in guard.unreadable_pages(app, lambda p: guard.granted(p, archive))]
    assert 'loan_detail' not in pages
    assert 'loan_list' in pages


def test_the_roles_are_the_subjects_of_the_guard(app):
    from kitebase import introspect
    subjects = access.subjects(app)
    assert 'library.archive' in subjects and subjects['library.archive']('Loan.read')
    assert not subjects['library.archive']('Book.read')
    # The inspector shows the page as the role receives it
    seen = introspect.node(app, 'pages.loan_detail', 'library.archive')['resolved']
    assert seen['refused'] == []
    assert not seen['value'].get('panels')
    assert introspect.node(app, 'pages.loan_detail')['resolved']['value']['panels'][0]['id'] == 'book'
    assert introspect.node(app, 'pages.loan_detail', 'library.office')['resolved']['refused'] == ['Loan.read']


def _block(blocks, title):
    return next(b for b in blocks if b['title'] == title)


def _cell(block, row, column):
    line = next(r for r in block['rows'] if r[0]['text'] == row)
    return line[block['columns'].index(column)]


def test_the_inspector_shows_what_a_role_implies_and_gives(app):
    from kitebase import introspect
    librarian = introspect.node(app, 'roles.library.librarian')['detail']
    assert [l['text'] for l in _block(librarian, 'Implies')['links']] == ['library.member']
    assert [l['text'] for l in _block(introspect.node(app, 'roles.library.member')['detail'],
                                      'Implied by')['links']] == ['library.librarian']
    tables = _block(librarian, 'Tables')
    # each answer names the roles of the closure whose own grants give it
    assert _cell(tables, 'Book', 'read')['title'] == 'by library.member'
    assert _cell(tables, 'Book', 'update')['title'] == 'by library.librarian'
    assert _cell(tables, 'Book', 'delete') == ''
    reader = _block(introspect.node(app, 'roles.library.reader')['detail'], 'Tables')
    assert _cell(reader, 'Loan', 'update')['tone'] == 'cond'
    desk = introspect.node(app, 'roles.library.desk')['detail']
    assert _cell(_block(desk, 'Tables'), 'User', 'label')['tone'] == 'no'
    renew = _block(librarian, 'Other permissions')
    assert _cell(renew, 'library.renew', 'Held')['tone'] == 'ok'
    opens = _block(librarian, 'Pages it opens')['links']
    assert {'text': 'loan_list', 'path': 'pages.loan_list', 'subject': 'library.librarian'} in opens
    archive = introspect.node(app, 'roles.library.archive')['detail']
    assert [r[0]['text'] for r in _block(archive, 'Pages it opens and cannot read')['rows']] == ['loan_list']


# ── Refresh: what the token says is read again ───────────────────────────────

def _stale(token):
    """The same token, as if issued before the last refresh interval."""
    payload = jwt.decode(token, 'secret', algorithms=['HS256'])
    return jwt.encode({**payload, 'last_refresh': 0}, 'secret', algorithm='HS256')


def _set_user(app, username, **values):
    with app.get_session() as session:
        user = session.query(app.models['User']).filter_by(username=username).one()
        for key, value in values.items():
            setattr(user, key, value)
        session.commit()


def test_a_role_taken_away_counts_from_the_next_refresh(app):
    auth = server_utils.AuthMiddleware(app.plugins.config, 'secret')
    token = auth.login(app.dispatcher, {'username': 'bea', 'password': 'pw'})['data']['token']
    _set_user(app, 'bea', roles=MEMBER)

    payload, new_token, error = auth.decode_and_refresh(token)
    assert payload['roles'] == LIBRARIAN        # not due yet: the token stands

    payload, new_token, error = auth.decode_and_refresh(_stale(token))
    assert error is None
    assert payload['roles'] == MEMBER           # this request already sees it
    assert jwt.decode(new_token, 'secret', algorithms=['HS256'])['roles'] == MEMBER


def test_a_disabled_account_is_refused_at_the_refresh(app):
    auth = server_utils.AuthMiddleware(app.plugins.config, 'secret')
    token = auth.login(app.dispatcher, {'username': 'bea', 'password': 'pw'})['data']['token']
    _set_user(app, 'bea', is_active=False)

    payload, new_token, error = auth.decode_and_refresh(_stale(token))
    assert payload is None and new_token is None
    assert error == 'Account is inactive'


def test_what_the_host_vouched_for_is_not_read_again(app):
    """auth/token signs the host's word: the user need not be in our table."""
    auth = server_utils.AuthMiddleware(app.plugins.config, 'secret')
    token = auth.issue_token({'username': 'guest', 'roles': MEMBER}, source='host')['data']['token']

    payload, new_token, error = auth.decode_and_refresh(_stale(token))
    assert error is None
    assert payload['roles'] == MEMBER
    assert jwt.decode(new_token, 'secret', algorithms=['HS256'])['src'] == 'host'


# ── Column groups: who edits users does not raise anyone's privileges ───────

# Users without the `acl` group, and with it read only.
KEEPER = ['+User.*']
VIEWER = ['+User.*', '+acl.read']


def _user(app, user_id):
    with app.get_session() as session:
        user = session.get(app.models['User'], user_id)
        return {'name': user.name, 'roles': user.roles, 'is_admin': user.is_admin}


def test_a_column_of_a_group_is_not_written_without_its_permission(app):
    result = as_user('db', {'table': 'User', 'method': 'update', 'id': 1, 'data': {
        'name': 'Ada', 'roles': ['library.librarian'], 'is_admin': True}}, exceptions=KEEPER)

    assert result['status'] == 'success'
    assert _user(app, 1) == {'name': 'Ada', 'roles': ['library.member'], 'is_admin': False}


def test_a_new_user_gets_the_default_of_a_column_it_cannot_write(app):
    result = as_user('db', {'table': 'User', 'method': 'create', 'data': {
        'username': 'dee', 'name': 'dee', 'password': 'a long secret', 'email': 'dee@example.com',
        'roles': ['library.librarian'], 'is_admin': True}}, exceptions=VIEWER)

    assert result['status'] == 'success'
    assert _user(app, result['data']['id']) == {'name': 'dee', 'roles': [], 'is_admin': False}


def test_the_group_written_with_its_permission(app):
    as_user('db', {'table': 'User', 'method': 'update', 'id': 1,
                   'data': {'roles': ['library.desk']}},
            exceptions=KEEPER + ['+acl.write'])
    assert _user(app, 1)['roles'] == ['library.desk']


def test_a_record_leaves_out_the_columns_it_cannot_read(app):
    hidden = as_user('db', {'table': 'User', 'method': 'get', 'id': 1}, exceptions=KEEPER)['data']
    shown = as_user('db', {'table': 'User', 'method': 'get', 'id': 1}, exceptions=VIEWER)['data']

    assert hidden['name'] == 'ada'
    assert not {'roles', 'acl_exceptions', 'is_admin'} & set(hidden)
    assert {'roles', 'acl_exceptions', 'is_admin'} <= set(shown)


def test_a_wildcard_query_leaves_them_out(app):
    result = as_user('query', {'format': 'dict', 'query': {'table': 'User'}}, exceptions=KEEPER)

    assert result['status'] == 'success'
    assert 'name' in result['data']['headers']
    assert not {'roles', 'acl_exceptions', 'is_admin'} & set(result['data']['headers'])


def test_naming_them_in_a_query_is_refused(app):
    """In the select, a filter or an ordering: a filter on `is_admin` would
    tell who the administrators are as surely as the column."""
    for query in ({'table': 'User', 'select': ['User.id', 'User.roles']},
                  {'table': 'User', 'select': ['User.id'],
                   'filters': {'conditions': [{'User.is_admin': True}]}},
                  {'table': 'User', 'select': ['User.id'], 'order_by': ['User.is_admin']}):
        result = as_user('query', {'query': query}, exceptions=KEEPER)
        assert result['code'] == 403, query
        assert 'acl.read' in result['message']
    assert as_user('query', {'query': {'table': 'User', 'select': ['User.id', 'User.roles']}},
                   exceptions=VIEWER)['status'] == 'success'


def test_a_list_of_db_get_refuses_them_too(app):
    assert as_user('db', {'table': 'User', 'method': 'get', 'order_by': 'is_admin'},
                   exceptions=KEEPER)['code'] == 403


def _fields(page):
    found = {}

    def walk(obj):
        if isinstance(obj, dict):
            if isinstance(obj.get('name'), str):
                found.setdefault(obj['name'], []).append(obj)
            for value in obj.values():
                walk(value)
        elif isinstance(obj, list):
            for item in obj:
                walk(item)

    walk(page)
    return found


def _tabs(page):
    sections = next(item for item in page['content']['layout'] if item.get('id') == 'sections')
    return [tab['id'] for tab in sections['pages']]


def test_the_user_form_hides_what_cannot_be_read(app):
    page = as_user('get_page', {'id': 'user_form'}, exceptions=KEEPER)['data']

    assert _tabs(page) == ['account']
    assert 'name' in _fields(page)
    assert not {'roles', 'acl_exceptions', 'is_admin'} & set(_fields(page))


def test_the_user_form_shows_read_only_what_cannot_be_written(app):
    page = as_user('get_page', {'id': 'user_form'}, exceptions=VIEWER)['data']
    fields = _fields(page)

    assert _tabs(page) == ['account', 'roles', 'access']
    assert all(f.get('readonly') for name in ('roles', 'acl_exceptions', 'is_admin')
               for f in fields[name])
    assert not fields['name'][0].get('readonly')


def test_a_table_wildcard_does_not_open_a_column_group(app):
    from acl.guard import granted
    assert granted('Book.read', ['*.read'])
    assert not granted('acl.read', ['*.read'])


def test_check_knows_the_permissions_of_the_groups(app):
    from acl.guard import _known_permissions
    assert {'acl.read', 'acl.write'} <= _known_permissions(app, _ACCESS)


# ── Record rules ─────────────────────────────────────────────────────────────

READER = ['library.reader']


def as_member(operation, parameters, roles=READER, member=1, **context):
    return CommandDispatcher().send({
        'operation': operation, 'parameters': parameters,
        'context': {'id': member, 'username': 'x', 'roles': list(roles),
                    'is_admin': False, 'acl_exceptions': [], **context}})


@pytest.fixture
def loans(app):
    """Loans 1-2 of member 1 (draft, closed), 3 of member 2; 4 of member 1 on
    another book."""
    with app.get_session() as session:
        Book, Loan = app.models['Book'], app.models['Loan']
        other = Book(title='Marcovaldo')
        session.add(other)
        session.flush()
        session.add_all([Loan(book_id=1, member_id=1, state='draft'),
                         Loan(book_id=1, member_id=1, state='closed'),
                         Loan(book_id=1, member_id=2, state='draft'),
                         Loan(book_id=other.id, member_id=1, state='draft')])
        session.commit()
    return app


def loan_ids(result):
    assert result['status'] == 'success', result.get('message')
    return sorted(row['id'] for row in result['data'])


def query_loans(roles=READER, member=1, **query):
    return as_member('query', {'format': 'records', 'query': {'table': 'Loan', **query}},
                     roles, member)


def test_a_condition_narrows_the_rows_of_a_query(loans):
    assert loan_ids(query_loans()) == [1, 2, 4]
    assert loan_ids(query_loans(member=2)) == [3]


def test_resolve_does_not_skip_the_condition(loans):
    assert loan_ids(query_loans(resolve=True)) == [1, 2, 4]


def test_conditions_from_two_roles_add_up(loans):
    assert loan_ids(query_loans(READER + ['library.closed'], member=2)) == [2, 3]


def test_a_grant_on_every_row_takes_the_conditions_in(loans):
    assert loan_ids(query_loans(READER + MEMBER, member=2)) == [1, 2, 3, 4]


def test_the_administrator_and_an_exception_see_every_row(loans):
    admin = CommandDispatcher().send({'operation': 'query', 'parameters': {
        'format': 'records', 'query': {'table': 'Loan'}},
        'context': {'id': 2, 'roles': READER, 'is_admin': True}})
    assert loan_ids(admin) == [1, 2, 3, 4]
    granted = CommandDispatcher().send({'operation': 'query', 'parameters': {
        'format': 'records', 'query': {'table': 'Loan'}},
        'context': {'id': 2, 'roles': READER, 'acl_exceptions': ['+Loan.read']}})
    assert loan_ids(granted) == [1, 2, 3, 4]


def test_a_field_missing_from_the_context_refuses(loans):
    result = query_loans(['library.branch'])
    assert result['code'] == 403
    assert 'branch_id' in result['message']
    assert loan_ids(as_member('query', {'format': 'records', 'query': {'table': 'Loan'}},
                              ['library.branch'], branch_id=2)) == [3]


def test_a_joined_table_with_a_condition_is_refused(loans):
    result = as_member('query', {'query': {
        'table': 'Book', 'select': ['Book.title', 'Loan.state'],
        'joins': [{'Loan': 'Loan.book_id = Book.id'}]}})
    assert result['code'] == 403
    assert 'only on some rows' in result['message']


def test_db_get_lists_and_opens_only_the_rows_it_reaches(loans):
    listed = as_member('db', {'table': 'Loan', 'method': 'get'})
    assert sorted(r['id'] for r in listed['data']['records']) == [1, 2, 4]
    assert listed['data']['total'] == 3
    assert as_member('db', {'table': 'Loan', 'method': 'get', 'id': 1})['status'] == 'success'
    assert as_member('db', {'table': 'Loan', 'method': 'get', 'id': 3})['code'] == 404


def _state(app, loan_id):
    with app.get_session() as session:
        return session.get(app.models['Loan'], loan_id).state


def test_an_update_is_judged_on_the_row_before_the_change(loans):
    update = lambda i, data: as_member('db', {'table': 'Loan', 'method': 'update',
                                              'id': i, 'data': data})
    assert update(1, {'state': 'closed'})['status'] == 'success'
    # closed now: the same change again is outside the condition
    assert update(1, {'state': 'draft'})['code'] == 403
    assert _state(loans, 1) == 'closed'
    # and a row the user cannot read does not exist for them
    assert update(3, {'state': 'closed'})['code'] == 404
    assert _state(loans, 3) == 'draft'


def test_a_condition_can_follow_a_relation(loans):
    delete = lambda i: as_member('db', {'table': 'Loan', 'method': 'delete', 'id': i})
    assert delete(4)['code'] == 403       # Marcovaldo
    assert delete(2)['status'] == 'success'


def test_a_created_row_must_satisfy_the_condition(loans):
    create = lambda data: as_member('db', {'table': 'Loan', 'method': 'create', 'data': data})
    assert create({'book_id': 1, 'member_id': 1})['status'] == 'success'
    refused = create({'book_id': 1, 'member_id': 2})
    assert refused['code'] == 403
    with loans.get_session() as session:
        assert session.query(loans.models['Loan']).count() == 5


def test_load_tree_opens_only_a_root_it_reaches(loans):
    assert as_member('load_tree', {'page': 'loan_form', 'id': 1})['status'] == 'success'
    assert as_member('load_tree', {'page': 'loan_form', 'id': 3})['code'] == 404


def test_save_tree_judges_the_root(loans):
    save = lambda root: as_member('save_tree', {'page': 'loan_form', 'root': root})
    assert save({'op': 'update', 'id': 2, 'values': {'state': 'draft'}})['code'] == 403
    assert save({'op': 'update', 'id': 3, 'values': {'state': 'closed'}})['code'] == 404
    assert save({'op': 'update', 'id': 1, 'values': {'state': 'closed'}})['status'] == 'success'
    created = save({'op': 'create', 'id': -1, 'values': {'book_id': 1, 'member_id': 2}})
    assert created['code'] == 403
    with loans.get_session() as session:
        assert session.query(loans.models['Loan']).count() == 4


# ── Record rules in a guarded session: code that reads for the user ─────────

@pytest.fixture
def guarded():
    """Open guarded sessions under a reader's context; all closed at the end."""
    from contextlib import ExitStack
    stack = ExitStack()

    def open_session(app, roles=READER, member=1, **context):
        kitebase.context.replace({'id': member, 'username': 'x', 'roles': list(roles),
                             'is_admin': False, 'acl_exceptions': [], **context})
        return access.guard_session(stack.enter_context(app.get_session()))

    yield open_session
    stack.close()
    kitebase.context.replace(None)


def _relation(app, owner, target):
    from sqlalchemy import inspect
    return next(name for name, rel in inspect(app.models[owner]).relationships.items()
                if rel.mapper.class_ is app.models[target])


def test_a_guarded_session_loads_only_the_rows_it_reaches(loans, guarded):
    session = guarded(loans)
    Loan = loans.models['Loan']
    assert sorted(l.id for l in session.query(Loan)) == [1, 2, 4]
    assert session.get(Loan, 3) is None


def test_a_collection_holds_the_visible_rows_only(loans, guarded):
    session = guarded(loans)
    book = session.get(loans.models['Book'], 1)
    assert sorted(l.id for l in getattr(book, _relation(loans, 'Book', 'Loan'))) == [1, 2]


def test_an_eager_load_is_narrowed_too(loans, guarded):
    from sqlalchemy.orm import joinedload, selectinload
    Book = loans.models['Book']
    name = _relation(loans, 'Book', 'Loan')
    for option in (selectinload, joinedload):
        session = guarded(loans)
        book = session.query(Book).options(option(getattr(Book, name))).filter(Book.id == 1).one()
        assert sorted(l.id for l in getattr(book, name)) == [1, 2], option.__name__


def test_system_reads_every_row(loans, guarded):
    session = guarded(loans)
    with access.system():
        assert session.query(loans.models['Loan']).count() == 4


def test_a_value_the_context_lacks_hides_the_rows(loans, guarded):
    session = guarded(loans, ['library.branch'])
    assert session.query(loans.models['Loan']).all() == []
    assert session.query(loans.models['Book']).count() == 2


# ── check reads the conditions ───────────────────────────────────────────────

def _with_role(app, monkeypatch, where):
    roles = dict(app.plugins.data['roles'])
    roles['library.probe'] = {'label': 'Probe', '$plugin': 'library',
                              'grants': ['Book.read', {'Loan.read': {'where': where}}]}
    monkeypatch.setitem(app.plugins.data, 'roles', roles)


def test_check_names_a_condition_that_does_not_compile(app, monkeypatch):
    _with_role(app, monkeypatch, {'membr_id': 1, 'book.titel': 'x'})
    found = acl_issues(app, 'acl-condition-invalid')
    assert 'membr_id' in found['roles.library.probe']


def test_check_reads_a_condition_from_the_definition_without_models(app, monkeypatch):
    _with_role(app, monkeypatch, {'membr_id': 1, 'book.titel': 'x'})
    monkeypatch.setattr(app, 'models', {})
    found = acl_issues(app, 'acl-condition-invalid')
    assert found['roles.library.probe'].endswith('Loan has no column membr_id')


def test_check_names_a_context_field_the_token_lacks(app, monkeypatch):
    _with_role(app, monkeypatch, {'member_id': '$ctx.branch_id', 'book.title': 'x'})
    assert 'roles.library.probe' not in acl_issues(app, 'acl-condition-invalid')
    found = acl_issues(app, 'acl-condition-context')
    assert '$ctx.branch_id' in found['roles.library.probe']
    assert 'roles.library.reader' not in found          # $ctx.id is in every token


def test_a_role_outside_the_client_takes_its_context_from_elsewhere(app, monkeypatch):
    # A member of a site: the fields come from the site's login, not the staff's token
    _with_role(app, monkeypatch, {'member_id': '$ctx.member_id'})
    roles = app.plugins.data['roles']
    monkeypatch.setitem(roles, 'library.probe', {**roles['library.probe'], 'client': False})
    assert 'roles.library.probe' not in acl_issues(app, 'acl-condition-context')
