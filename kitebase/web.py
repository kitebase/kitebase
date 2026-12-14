"""
Pages a plugin serves as HTML, under a path of their own.

The API answers JSON to a client that holds a token; some answers are pages a
browser asks for by URL: a site, a public form. A plugin registers what answers
them, and the application's config says where they are mounted:

    register_web('site', handle, base=lambda config: (config.get('site') or {}).get('base'))

`handle(app, request) -> WebReply` gets the path under the base, never the base
itself, and where the API is mounted (`request.api`, '/kitebase'): the URLs
the API gives out, a media file's among them, hang from there. A route answers
GET and POST: a POST brings its form fields, and every request its cookies and
headers. A reply sets cookies with `set_cookie`, and `sign` and `unsign` keep
a value the browser holds from being forged: a session, a return address. `base(config)` returns where the plugin is mounted ('/site', '' for the
root) or None to stay out. Both adapters mount the same routes (`mounted`) and
answer through `answer`, so FastAPI and Flask serve the same bytes.

The routes are registered before the compiled client, so a site under /site
wins over a client mounted at "/".
"""
import base64
import hashlib
import hmac
import logging
import time
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from kitebase.errors import NotFound
from kitebase.registry import Registry, caller

log = logging.getLogger('kitebase')


@dataclass(frozen=True)
class WebRequest:
    path: str                                   # under the base, without the leading '/'
    query: Dict[str, str] = field(default_factory=dict)
    api: str = ''                               # where the API is mounted, '/kitebase'
    method: str = 'GET'
    form: Dict[str, str] = field(default_factory=dict)       # the fields of a POST
    cookies: Dict[str, str] = field(default_factory=dict)
    headers: Dict[str, str] = field(default_factory=dict)    # names in lower case


@dataclass
class WebReply:
    body: Union[str, bytes] = ''
    status: int = 200
    content_type: str = 'text/html; charset=utf-8'
    headers: Dict[str, str] = field(default_factory=dict)
    cookies: List[str] = field(default_factory=list)          # Set-Cookie values (set_cookie)


Handler = Callable[[Any, WebRequest], WebReply]
Base = Callable[[Dict[str, Any]], Optional[str]]


@dataclass(frozen=True)
class WebRoute:
    name: str
    owner: str
    handle: Handler
    base: Base


_ROUTES: Registry[WebRoute] = Registry('web routes', 'web route')


def register_web(name: str, handle: Handler, *, base: Base) -> None:
    """Declare that the calling module answers the pages of `name`."""
    owner = caller()
    _ROUTES.add(name, WebRoute(name, owner, handle, base), owner=owner)


def mounted(config: Dict[str, Any]) -> List[Tuple[str, WebRoute]]:
    """(base, route) for every route the configuration mounts.

    A base is '' or starts with '/' and does not end with one: anything else,
    or two routes on the same base, is an error at startup rather than a page
    that answers from the wrong place.
    """
    found: List[Tuple[str, WebRoute]] = []
    taken: Dict[str, str] = {}
    for route in _ROUTES.values():
        base = route.base(config)
        if base is None:
            continue
        if base and (not base.startswith('/') or base.endswith('/')):
            raise ValueError(f"web route '{route.name}': base {base!r} starts with '/' "
                             f"and does not end with one, as in '/site' ('' for the root)")
        if base in taken:
            raise ValueError(f"web routes '{taken[base]}' and '{route.name}' "
                             f"are both mounted on {base or '/'}")
        taken[base] = route.name
        found.append((base, route))
    return found


def answer(app: Any, route: WebRoute, request: WebRequest) -> WebReply:
    """What the route answers, with its failures turned into pages."""
    path = request.path
    try:
        return route.handle(app, replace(request, path=path.strip('/')))
    except NotFound as e:
        return WebReply(_error_page(404, str(e) or 'Not found'), 404)
    except Exception:
        log.exception("web route '%s' failed on %r", route.name, path)
        return WebReply(_error_page(500, 'The page could not be built'), 500)


def _error_page(status: int, message: str) -> str:
    from html import escape
    return (f'<!doctype html><html><head><meta charset="utf-8"><title>{status}</title></head>'
            f'<body><h1>{status}</h1><p>{escape(message)}</p></body></html>')


# ── Cookies and signed values ────────────────────────────────────────────────

def set_cookie(name: str, value: str, *, max_age: Optional[int] = None, path: str = '/',
               secure: bool = False) -> str:
    """A Set-Cookie value out of reach of the page's scripts (HttpOnly) and sent
    back on a link from another site but not on its form (SameSite=Lax).
    `max_age=0` clears it."""
    parts = [f'{name}={value}', f'Path={path}', 'HttpOnly', 'SameSite=Lax']
    if max_age is not None:
        parts.append(f'Max-Age={max_age}')
    if secure:
        parts.append('Secure')
    return '; '.join(parts)


_SECRET: List[bytes] = []


def set_secret(secret_key: str) -> None:
    """The application's secret, which the adapters give when they mount the routes."""
    _SECRET[:] = [secret_key.encode()]


def _mac(purpose: str, payload: str) -> str:
    if not _SECRET:
        raise RuntimeError('Nothing can be signed: no secret (mount the routes first)')
    key = hmac.new(_SECRET[0], f'kitebase.web.{purpose}'.encode(), hashlib.sha256).digest()
    digest = hmac.new(key, payload.encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest[:18]).decode()


def sign(value: str, purpose: str) -> str:
    """`value` with the time and a signature: only this server could have written
    it, for this purpose. The value travels readable, so it holds no secret."""
    payload = f'{base64.urlsafe_b64encode(value.encode()).decode()}.{int(time.time())}'
    return f'{payload}.{_mac(purpose, payload)}'


def unsign(token: Optional[str], purpose: str, max_age: int) -> Optional[str]:
    """The value of a `sign` for this purpose not older than `max_age` seconds; None otherwise."""
    try:
        encoded, issued, mac = (token or '').split('.')
        if not hmac.compare_digest(mac, _mac(purpose, f'{encoded}.{issued}')):
            return None
        if time.time() - int(issued) > max_age:
            return None
        return base64.urlsafe_b64decode(encoded.encode()).decode()
    except (ValueError, UnicodeDecodeError):
        return None
