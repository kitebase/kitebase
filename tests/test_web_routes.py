"""The web routes on both frameworks: a plugin's pages under the base config names.

What is proven is the translation, the same on Flask and on FastAPI: the path
under the base reaches the handler, the reply comes back with its status and
type, the handler learns where the API is mounted, a POST brings its form and
the cookies come and go, the base without a slash redirects, a NotFound is a
404 page and a failure a 500 page. A base the configuration does not give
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
        web.mounted({'pages': {'base': base}})


def test_two_routes_on_one_base_are_refused():
    web.register_web('other', handle, base=lambda config: '/site')
    with pytest.raises(ValueError, match='both mounted'):
        web.mounted({'pages': {'base': '/site'}})


@pytest.mark.parametrize('framework', ['flask', 'fastapi'])
def test_a_post_brings_its_form_and_the_cookies_come_and_go(framework):
    c = client(framework, {'pages': {'base': '/site'}})
    r = c.post('/site/echo', data={'name': 'Anna'})
    assert body(r) == b'<p>POST Anna </p>'
    cookie = r.headers['set-cookie']
    assert cookie.startswith('seen=yes') and 'HttpOnly' in cookie and 'SameSite=Lax' in cookie
    r = c.get('/site/echo', headers={'Cookie': 'seen=yes'})
    assert body(r) == b'<p>GET  yes</p>'


def test_a_signed_value_comes_back_only_as_it_was_signed(monkeypatch):
    web.set_secret(SECRET)
    token = web.sign('reader:anna', 'session')
    assert web.unsign(token, 'session', 60) == 'reader:anna'
    assert web.unsign(token, 'next', 60) is None                    # another purpose
    encoded, issued, mac = token.split('.')
    forged = web.sign('staff:admin', 'session').split('.')[0]
    assert web.unsign(f'{forged}.{issued}.{mac}', 'session', 60) is None
    assert web.unsign('rubbish', 'session', 60) is None and web.unsign(None, 'session', 60) is None
    monkeypatch.setattr(web.time, 'time', lambda: int(issued) + 61)
    assert web.unsign(token, 'session', 60) is None                  # too old
