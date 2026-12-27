"""The compiled client: where it is mounted, and how it is served.

`client:` in config.yaml says what kitebase is for an application — the
application itself (`role: app`, at "/") or the admin of a host (`role: admin`,
under /admin/) — and the two adapters serve `<app>/clientui/` there, handing
index.html to any path that is a page of the single-page application rather
than a file.
"""
from types import SimpleNamespace

import pytest

import kitebase.server_utils as srv
from kitebase.diagnostics import _check_client
from kitebase.clientui import (IMAGE_MAX_BYTES, client_look, client_settings, signin_texts,
                               theme_settings)


# -- The rule -----------------------------------------------------------------------

@pytest.mark.parametrize("section, expected", [
    (None, ('app', '', None, None)),
    ({'role': 'admin'}, ('admin', '/admin', None, None)),
    ({'role': 'admin', 'login': '/login', 'logout': '/logout'},
     ('admin', '/admin', '/login', '/logout')),
    ({'role': 'admin', 'base': '/backoffice/'}, ('admin', '/backoffice', None, None)),
    ({'role': 'app', 'base': '/'}, ('app', '', None, None)),
])
def test_the_role_gives_the_defaults(section, expected):
    config = {} if section is None else {'client': section}
    assert tuple(client_settings(config)) == expected


@pytest.mark.parametrize("section, message", [
    ({'role': 'backoffice'}, "client.role 'backoffice'"),
    ({'base': 'admin'}, "must start with '/'"),
    ({'role': 'admin', 'login': 'login'}, "client.login 'login'"),
    ({'role': 'admin', 'logout': 'logout'}, "client.logout 'logout'"),
])
def test_a_mount_nobody_would_find_is_refused(section, message):
    with pytest.raises(ValueError, match=message):
        client_settings({'client': section})


def _issues(config):
    issues = []
    _check_client(SimpleNamespace(plugins=SimpleNamespace(config=config)), issues)
    return [(i['severity'], i['code']) for i in issues]


def test_check_reports_a_login_page_the_application_has_no_host_for():
    assert _issues({'client': {'role': 'app', 'login': '/login'}}) == [
        ('warning', 'client-login-without-host')]
    assert _issues({'client': {'role': 'admin', 'login': '/login',
                               'logout': '/logout'}}) == []
    assert _issues({'client': {'role': 'nope'}}) == [('error', 'client-config')]


def test_check_reports_a_host_login_nobody_can_leave():
    """Without a logout, leaving the client keeps the host's session, and
    auth/token hands a token back at once."""
    assert _issues({'client': {'role': 'admin', 'login': '/login'}}) == [
        ('warning', 'client-login-without-logout')]


# -- Serving it ---------------------------------------------------------------------

@pytest.fixture
def app_dir(tmp_path):
    client = tmp_path / 'clientui'
    (client / '_app').mkdir(parents=True)
    (client / 'index.html').write_text('<!doctype html>the client', encoding='utf-8')
    (client / '_app' / 'start.js').write_text('// a chunk', encoding='utf-8')
    return tmp_path


ADMIN = {'client': {'role': 'admin'}}


def _flask(app_dir, config):
    flask = pytest.importorskip('flask')
    app = flask.Flask(__name__)

    @app.route('/')
    def home():
        return 'the host'

    served = srv.serve_client_flask(app, app_dir, config)
    return served, _buffered_client(app)


def _buffered_client(app):
    """A Flask test client that reads each response whole, closing the file a
    static route opened: unbuffered, it stays open until the response is."""
    client = app.test_client()
    open_ = client.open
    client.open = lambda *args, **kwargs: open_(*args, buffered=True, **kwargs)
    return client


def _fastapi(app_dir, config):
    fastapi = pytest.importorskip('fastapi')
    testclient = pytest.importorskip('fastapi.testclient')
    app = fastapi.FastAPI()

    @app.get('/')
    def home():
        return 'the host'

    served = srv.serve_client_fastapi(app, app_dir, config)
    return served, testclient.TestClient(app)


@pytest.fixture(params=['flask', 'fastapi'])
def serve(request):
    return _flask if request.param == 'flask' else _fastapi


def test_an_admin_lives_under_admin_and_leaves_the_root_to_the_host(serve, app_dir):
    served, client = serve(app_dir, ADMIN)
    assert served
    assert 'the host' in client.get('/').text
    assert 'the client' in client.get('/admin/').text
    assert client.get('/admin/_app/start.js').text == '// a chunk'


def test_a_page_of_the_client_gets_index_html(serve, app_dir):
    _, client = serve(app_dir, ADMIN)
    response = client.get('/admin/app/rapportini')
    assert response.status_code == 200
    assert 'the client' in response.text


def test_the_page_is_asked_again_at_every_visit(serve, app_dir):
    """It names the files of one build: kept, it would ask for those of the last."""
    _, client = serve(app_dir, ADMIN)
    for path in ('/admin/', '/admin/app/rapportini'):
        assert 'no-cache' in client.get(path).headers['cache-control'], path


def test_the_application_itself_is_served_at_the_root(app_dir):
    """With `role: app` the client IS the application: nothing else at "/"."""
    flask = pytest.importorskip('flask')
    app = flask.Flask(__name__)
    assert srv.serve_client_flask(app, app_dir, {})
    client = _buffered_client(app)
    assert 'the client' in client.get('/').text
    assert 'the client' in client.get('/login').text


def test_without_a_build_nothing_is_registered(serve, tmp_path):
    served, client = serve(tmp_path, ADMIN)
    assert served is False
    assert client.get('/admin/').status_code == 404


# -- What the login page shows before anyone is signed in --------------------------

def test_the_signin_texts_are_strings_and_nothing_else():
    config = {'client': {'signin': {'subtitle': 'A demo', 'hint': 'Try admin / admin',
                                    'secret': 'x', 'title': 5}}}
    assert signin_texts(config) == {'subtitle': 'A demo', 'hint': 'Try admin / admin'}
    assert signin_texts({}) == {}
    assert signin_texts({'client': {'signin': 'not a mapping'}}) == {}


def test_info_carries_the_title_and_the_signin_texts():
    info = srv.get_app_info({'name': 'bench', 'title': 'Bench',
                             'client': {'role': 'app', 'signin': {'hint': 'Try it'}}},
                            '/kitebase')
    client = info['data']['client']
    assert client['title'] == 'Bench'
    assert client['signin'] == {'hint': 'Try it'}


# -- The look: icon, favicon, header --------------------------------------------------

SVG = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 8 8"/>'


def test_the_icon_travels_inline_and_the_favicon_only_when_given(tmp_path):
    (tmp_path / 'assets').mkdir()
    (tmp_path / 'assets' / 'logo.svg').write_bytes(SVG)
    look = client_look({'client': {'icon': 'assets/logo.svg'}}, tmp_path)
    assert look['icon'].startswith('data:image/svg+xml;base64,')
    assert look['favicon'] is None         # the client falls back to the icon
    assert look['header'] == {}


def test_the_header_keeps_the_values_of_the_right_type():
    config = {'client': {'header': {'subtitle': 'Branch', 'height': 56, 'color': 'red'}}}
    assert client_look(config, None)['header'] == {'subtitle': 'Branch', 'height': 56}
    for height in (0, -3, '56', True):
        assert client_look({'client': {'header': {'height': height}}}, None)['header'] == {}


def test_an_image_that_cannot_travel_is_left_out_and_check_says_why(tmp_path):
    (tmp_path / 'big.png').write_bytes(b'x' * (IMAGE_MAX_BYTES + 1))
    (tmp_path / 'logo.gif').write_bytes(b'GIF')
    config = {'client': {'icon': 'big.png', 'favicon': 'missing.svg'}}
    assert client_look(config, tmp_path) == {'header': {}, 'theme': {}, 'icon': None,
                                            'icon_dark': None, 'favicon': None}

    def issues(config):
        found = []
        app = SimpleNamespace(plugins=SimpleNamespace(config=config, app_root=tmp_path))
        _check_client(app, found)
        return [(i['severity'], i['code'], i['path']) for i in found]

    assert issues(config) == [('warning', 'client-image', 'config.client.icon'),
                              ('warning', 'client-image', 'config.client.favicon')]
    assert issues({'client': {'icon': 'logo.gif'}}) == [
        ('warning', 'client-image', 'config.client.icon')]


def test_info_carries_the_look(tmp_path):
    (tmp_path / 'fav.svg').write_bytes(SVG)
    info = srv.get_app_info({'name': 'bench', 'client': {
        'favicon': 'fav.svg', 'header': {'height': 48}}}, '/kitebase', tmp_path)
    client = info['data']['client']
    assert client['favicon'].startswith('data:image/svg+xml;base64,')
    assert client['icon'] is None
    assert client['header'] == {'height': 48}


def test_the_tabs_are_there_unless_the_application_says_no():
    def tabs(client):
        info = srv.get_app_info({'name': 'bench', 'client': client}, '/kitebase')
        return info['data']['client']['tabs']

    assert tabs(None) is True
    assert tabs({'tabs': True}) is True
    assert tabs({'tabs': False}) is False


def test_the_theme_keeps_the_known_keys_with_a_usable_value():
    config = {'client': {'theme': {
        'font': "Ubuntu, 'Segoe UI', sans-serif", 'accent': '#0f766e',
        'danger': 'rgb(200, 30, 30)', 'success': 'oklch(0.6 0.15 150)',
        'warning': 'red; background: url(x)', 'radius': '4px'}}}
    assert theme_settings({'client': {'theme': {'accent': 'teal'}}}) == {'accent': 'teal'}
    assert theme_settings(config) == {
        'font': "Ubuntu, 'Segoe UI', sans-serif", 'accent': '#0f766e',
        'danger': 'rgb(200, 30, 30)', 'success': 'oklch(0.6 0.15 150)'}
    assert theme_settings({}) == {}
    assert theme_settings({'client': {'theme': 'teal'}}) == {}


def test_check_says_what_of_the_theme_the_client_will_not_see():
    config = {'client': {'theme': {'accent': 'teal blue', 'radius': '4px', 'font': 'Inter'}}}
    issues = []
    _check_client(SimpleNamespace(plugins=SimpleNamespace(config=config)), issues)
    assert [(i['code'], i['path']) for i in issues] == [
        ('client-theme', 'config.client.theme.accent'),
        ('client-theme', 'config.client.theme.radius')]


def test_the_dark_palette_has_its_own_colours_and_only_colours():
    config = {'client': {'theme': {'accent': '#0f766e', 'dark': {
        'accent': '#2dd4bf', 'font': 'Georgia', 'danger': 'not a colour!'}}}}
    assert theme_settings(config) == {'accent': '#0f766e', 'dark': {'accent': '#2dd4bf'}}
    assert theme_settings({'client': {'theme': {'dark': {'font': 'x'}}}}) == {}

    issues = []
    _check_client(SimpleNamespace(plugins=SimpleNamespace(config=config)), issues)
    assert [i['path'] for i in issues] == ['config.client.theme.dark.font',
                                           'config.client.theme.dark.danger']

