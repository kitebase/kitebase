"""The web routes on both frameworks: a plugin's pages under the base config names.

What is proven is the translation, the same on Flask and on FastAPI: the path
under the base reaches the handler, the reply comes back with its status and
type, the handler learns where the API is mounted, a POST brings its form, its
files or its body and the cookies come and go, the base without a slash redirects, a NotFound is a
404 page and a failure a 500 page. The narrower base answers first, and one
already taken is refused. A base the configuration does not give
mounts nothing; at the root the pages leave the compiled client and the API where
they are. A signed value comes back only as it was signed, for its
purpose, in time.
"""
from types import SimpleNamespace

import pytest

import kitebase.server_utils as srv
from kitebase import web
from kitebase.endpoints import CommandDispatcher, _ENDPOINTS
from kitebase.errors import NotFound

SECRET = 'test-secret-key-long-enough-for-hs256'


def handle(app, request):
    if request.path == 'missing':
        raise NotFound('No page missing')
    if request.path == 'broken':
        raise RuntimeError('boom')
    if request.path == 'echo':
        reply = web.WebReply(f"<p>{request.method} {request.form.get('name', '')} "
                             f"{request.cookies.get('seen', '')}</p>")
        reply.cookies.append(web.set_cookie('seen', 'yes', max_age=60))
        return reply
    if request.path == 'api':
        return web.WebReply(f'<p>{request.api}</p>')
    if request.path == 'style.css':
        return web.WebReply(b'body{}', content_type='text/css')
    return web.WebReply(f'<p>{request.path or "index"} {request.query.get("q", "")}</p>')


@pytest.fixture(autouse=True)
def route():
    saved = web._ROUTES.snapshot()
    web.register_web('pages', handle, base=lambda config: (config.get('pages') or {}).get('base'))
    yield
    web._ROUTES.restore(saved)


def client(framework, config, app_dir=None):
    app = SimpleNamespace(dispatcher=CommandDispatcher(), media=None)
    app.dispatcher.endpoints = dict(_ENDPOINTS)
    config = {'api': {'prefix': 'kitebase'}, **config}
    if framework == 'flask':
        from flask import Flask
        host = Flask(__name__)
        srv.register_flask(host, app, SimpleNamespace(config=config), SECRET)
        if app_dir:
            srv.serve_client_flask(host, app_dir, config)
        return host.test_client()
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    host = FastAPI()
    srv.register_fastapi(host, app, SimpleNamespace(config=config), SECRET)
    if app_dir:
        srv.serve_client_fastapi(host, app_dir, config)
    return TestClient(host, follow_redirects=False)


def body(r):
    return r.content if hasattr(r, 'content') else r.data


@pytest.mark.parametrize('framework', ['flask', 'fastapi'])
def test_pages_under_the_base(framework):
    c = client(framework, {'pages': {'base': '/site'}})
    r = c.get('/site/')
    assert r.status_code == 200 and body(r) == b'<p>index </p>'
    r = c.get('/site/about/team?q=x')
    assert r.status_code == 200 and body(r) == b'<p>about/team x</p>'
    assert r.headers['content-type'].startswith('text/html')
    r = c.get('/site/style.css')
    assert r.headers['content-type'].startswith('text/css')


@pytest.mark.parametrize('framework', ['flask', 'fastapi'])
def test_the_handler_knows_where_the_api_is(framework):
    r = client(framework, {'pages': {'base': '/site'}, 'api': {'prefix': 'api/v1'}}).get('/site/api')
    assert body(r) == b'<p>/api/v1</p>'


@pytest.mark.parametrize('framework', ['flask', 'fastapi'])
def test_the_base_redirects_to_its_slash(framework):
    r = client(framework, {'pages': {'base': '/site'}}).get('/site')
    assert r.status_code in (301, 302, 307, 308)
    assert r.headers['location'].endswith('/site/')


@pytest.mark.parametrize('framework', ['flask', 'fastapi'])
def test_failures_are_pages(framework):
    c = client(framework, {'pages': {'base': '/site'}})
    r = c.get('/site/missing')
    assert r.status_code == 404 and b'No page missing' in body(r)
    r = c.get('/site/broken')
    assert r.status_code == 500 and b'boom' not in body(r)


@pytest.mark.parametrize('framework', ['flask', 'fastapi'])
def test_no_base_mounts_nothing(framework):
    assert client(framework, {}).get('/site/').status_code == 404


@pytest.mark.parametrize('framework', ['flask', 'fastapi'])
def test_pages_at_the_root_leave_the_admin_and_the_api_where_they_are(framework, tmp_path):
    (tmp_path / 'clientui').mkdir()
    (tmp_path / 'clientui/index.html').write_text('the client', encoding='utf-8')
    c = client(framework, {'pages': {'base': ''}, 'client': {'role': 'admin'}}, tmp_path)
    assert body(c.get('/')) == b'<p>index </p>'
    assert body(c.get('/about')) == b'<p>about </p>'
    for path in ('/admin/', '/admin/app/books'):
        r = c.get(path)
        assert body(r) == b'the client', path
        r.close()
    assert c.get('/kitebase/info').headers['content-type'].startswith('application/json')


@pytest.mark.parametrize('base', ['site', '/site/'])
def test_a_malformed_base_is_refused(base):
    with pytest.raises(ValueError, match="starts with '/'"):
        web.mounted({'pages': {'base': base}}, '/kitebase')


def test_two_routes_on_one_base_are_refused():
    web.register_web('other', handle, base=lambda config: '/site')
    with pytest.raises(ValueError, match='both mounted'):
        web.mounted({'pages': {'base': '/site'}}, '/kitebase')


@pytest.mark.parametrize('base', ['/kitebase', '/kitebase/media'])
def test_a_base_of_the_api_is_refused(base):
    with pytest.raises(ValueError, match='belongs to the API'):
        web.mounted({'pages': {'base': base}}, '/kitebase')


def test_a_base_that_only_starts_like_the_api_is_not_the_api():
    assert web.mounted({'pages': {'base': '/kitebases'}}, '/kitebase')
    assert web.mounted({'pages': {'base': '/site'}}, '')       # the host's blueprint decides


def test_the_base_of_the_client_is_refused():
    with pytest.raises(ValueError, match='where the client is mounted'):
        web.mounted({'pages': {'base': '/admin'}, 'client': {'role': 'admin'}}, '/kitebase')


def test_the_log_says_where_to_look(caplog):
    caplog.set_level('INFO', logger='kitebase')
    web.mounted({'api': {'port': 8300}, 'pages': {'base': '/site'}}, '/kitebase')
    web.mounted({'pages': {'base': ''}}, '/kitebase')
    assert caplog.messages == ['pages: http://localhost:8300/site/', 'pages: /']


@pytest.mark.parametrize('framework', ['flask', 'fastapi'])
def test_the_narrower_base_answers_first(framework):
    """The wider ones are registered before: the order of the plugins decides nothing."""
    web.register_web('api', lambda app, r: web.WebReply(f'api {r.path}'), base=lambda c: '/api')
    web.register_web('v1', lambda app, r: web.WebReply(f'v1 {r.path}'), base=lambda c: '/api/v1')
    c = client(framework, {'pages': {'base': ''}})
    assert body(c.get('/api/v1/token')) == b'v1 token'
    assert body(c.get('/api/v2/token')) == b'api v2/token'
    assert body(c.get('/about')) == b'<p>about </p>'


@pytest.mark.parametrize('framework', ['flask', 'fastapi'])
def test_a_multipart_brings_its_files_and_no_body(framework):
    seen = {}

    def receive(app, request):
        seen.update(form=request.form, body=request.body,
                    files={k: (f.filename, f.read(1_000_000)) for k, f in request.files.items()})
        return web.WebReply('ok')

    web.register_web('gate', receive, base=lambda config: '/gate')
    content = b'0123456789' * 20_000                # more than one chunk
    c = client(framework, {})
    if framework == 'flask':
        import io
        r = c.post('/gate/upload', data={'token': 'abc', 'file': (io.BytesIO(content), 'a.json')},
                   content_type='multipart/form-data')
    else:
        r = c.post('/gate/upload', data={'token': 'abc'}, files={'file': ('a.json', content)})
    assert body(r) == b'ok'
    assert seen == {'form': {'token': 'abc'}, 'body': b'', 'files': {'file': ('a.json', content)}}


@pytest.mark.parametrize('framework', ['flask', 'fastapi'])
@pytest.mark.parametrize('kind, sent, form', [
    ('application/json', b'{"b": 1,  "a": 2}', {}),
    ('application/x-www-form-urlencoded', b'name=Anna&x=1', {'name': 'Anna', 'x': '1'}),
])
def test_the_body_arrives_as_it_was_sent(framework, kind, sent, form):
    """Byte for byte: a signature is computed on them. A form is read as well."""
    seen = {}

    def receive(app, request):
        seen.update(body=request.body, form=request.form, files=request.files)
        return web.WebReply('ok')

    web.register_web('gate', receive, base=lambda config: '/gate')
    c = client(framework, {})
    payload = {'data': sent} if framework == 'flask' else {'content': sent}
    assert body(c.post('/gate/hook', headers={'Content-Type': kind}, **payload)) == b'ok'
    assert seen == {'body': sent, 'form': form, 'files': {}}


@pytest.mark.parametrize('framework', ['flask', 'fastapi'])
def test_a_post_brings_its_form_and_the_cookies_come_and_go(framework):
    c = client(framework, {'pages': {'base': '/site'}})
    r = c.post('/site/echo', data={'name': 'Anna'})
    assert body(r) == b'<p>POST Anna </p>'
    cookie = r.headers['set-cookie']
    assert cookie.startswith('seen=yes') and 'HttpOnly' in cookie and 'SameSite=Lax' in cookie
    r = c.get('/site/echo', headers={'Cookie': 'seen=yes'})
    assert body(r) == b'<p>GET  yes</p>'


@pytest.mark.parametrize('framework', ['flask', 'fastapi'])
def test_one_route_answers_on_several_bases(framework):
    web.register_web('gate', lambda app, r: web.WebReply(f'{r.base} {r.path}'),
                     base=lambda config: ['/one', '/two'])
    c = client(framework, {})
    assert body(c.get('/one/a')) == b'/one a'
    assert body(c.get('/two/b')) == b'/two b'


@pytest.mark.parametrize('framework', ['flask', 'fastapi'])
def test_a_name_sent_twice_counts_for_the_first(framework):
    c = client(framework, {'pages': {'base': '/site'}})
    assert body(c.get('/site/about?q=1&q=2')) == b'<p>about 1</p>'
    r = c.post('/site/echo', headers={'Content-Type': 'application/x-www-form-urlencoded'},
               **{'data' if framework == 'flask' else 'content': b'name=Anna&name=Bruno'})
    assert body(r) == b'<p>POST Anna </p>'


def test_a_signed_value_comes_back_only_as_it_was_signed(monkeypatch):
    web.set_secret(SECRET)
    token = web.sign('reader:anna', 'session')
    assert web.unsign(token, 'session', 60) == 'reader:anna'
    assert web.unsign(token, 'next', 60) is None                    # another purpose
    encoded, issued, mac = token.split('.')
    forged = web.sign('staff:admin', 'session').split('.')[0]
    assert web.unsign(f'{forged}.{issued}.{mac}', 'session', 60) is None
    assert web.unsign('rubbish', 'session', 60) is None and web.unsign(None, 'session', 60) is None
    assert web.unsign(f'{encoded}.{issued}.\xe9', 'session', 60) is None
    monkeypatch.setattr(web.time, 'time', lambda: int(issued) + 61)
    assert web.unsign(token, 'session', 60) is None                  # too old
