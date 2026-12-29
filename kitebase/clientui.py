"""
kitebase.clientui — where the compiled client is mounted, and who logs people in.

Kitebase has two natures, and an application says which one it has in the
`client:` section of its config.yaml:

    client:
      role: app | admin   # app:   kitebase IS the application and owns "/"
                          # admin: kitebase is the admin of a host application,
                          #        mounted under /admin/; "/" belongs to the host
      login: /login       # the host's login page; absent = the client's own login
      logout: /logout     # the host's page that ends its session
      base: /backoffice   # only to mount somewhere else than the role says
      signin:             # what the client's own login page shows, before
        subtitle: ...     # anyone is signed in: public by construction,
        hint: ...         # a demo's "try admin / admin"
      tabs: false         # one work at a time; absent = a tab for each
      icon: assets/logo.svg       # the mark in the header and on the login page
      icon_dark: assets/logo-dark.svg  # on the dark palette; absent = the icon
      favicon: assets/fav.svg     # the browser tab's; absent = the icon
      header:
        subtitle: ...     # a second line under the title
        height: 56        # px; absent = the compact header
      theme:
        font: "Ubuntu, sans-serif"   # a family the browser has; nothing is downloaded
        accent: "#0f766e"            # the brand colour; its shades are mixed from it
        danger: ...                  # success, warning: only to change the defaults
        dark:                        # the dark palette's colours; absent = the
          accent: "#2dd4bf"          # light ones, lightened

The icon, the favicon, the header and the theme are public too: the login page shows them.
The files are read relative to the application's directory and travel inline,
as data URLs, so the client needs no route to fetch them, in dev or built.

The login is a second axis, not a consequence of the role: a host may have no
users of its own (a public showcase), and then its admin logs people in itself.
With a host login the client takes its token from the host's session, so
leaving has to end that session too: that is what `logout` points to.

The compiled client always lives in `<app>/clientui/`: the directory says what it
is, the configuration says where it is mounted. `static/` stays the host's, with
the route its framework gives it.

Pure: no web framework is imported here, so `check`, `kitebase dev` and the
servers read the same rule.
"""
import base64
import re
from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

ROLES = ('app', 'admin')
DEFAULT_ROLE = 'app'
DEFAULT_BASE = {'app': '', 'admin': '/admin'}

# The directory of an application that holds its compiled client.
CLIENT_DIR = 'clientui'


class ClientSettings(NamedTuple):
    role: str
    base: str              # '' for the root, otherwise '/path' without a trailing slash
    login: Optional[str]   # the host's login page, or None when the client logs in
    logout: Optional[str]  # the host's page that ends its session


def client_settings(config: Dict[str, Any]) -> ClientSettings:
    """
    The `client:` section of an application's config.yaml, checked.

    Raises:
        ValueError: on a role outside ROLES, or a path that does not start
            with '/' — the client would be mounted where nobody looks
    """
    section = config.get('client') or {}
    role = section.get('role', DEFAULT_ROLE)
    if role not in ROLES:
        raise ValueError(f"client.role '{role}' is not one of {', '.join(ROLES)}")

    base = section.get('base', DEFAULT_BASE[role])
    base = '' if base in (None, '', '/') else str(base)
    if base and not base.startswith('/'):
        raise ValueError(f"client.base '{base}' must start with '/'")
    base = base.rstrip('/')

    login = _page(section, 'login')
    logout = _page(section, 'logout')
    return ClientSettings(role, base, login, logout)


def tabs_enabled(config: Dict[str, Any]) -> bool:
    """`client.tabs`: whether the menu opens each work in a tab of its own.
    Only `false` turns them off."""
    return (config.get('client') or {}).get('tabs') is not False


# Language, script and region of a BCP 47 tag: what the browser's Intl takes.
# Anything it cannot parse (`it_IT`) would make every date a RangeError.
_LOCALE_TAG = re.compile(r'[a-z]{2,3}(-[a-z]{4})?(-([a-z]{2}|[0-9]{3}))?', re.IGNORECASE)


def format_locale(config: Dict[str, Any]) -> Optional[str]:
    """`format_locale`: how the client writes dates and numbers, `it` or `en-GB`.
    None = as each browser does; so does a tag no browser reads, which `check`
    reports."""
    tag = config.get('format_locale')
    return tag if isinstance(tag, str) and _LOCALE_TAG.fullmatch(tag) else None


SIGNIN_KEYS = ('subtitle', 'hint')


def signin_texts(config: Dict[str, Any]) -> Dict[str, str]:
    """The texts of `client.signin`, strings only: what the login page may
    show to someone not signed in."""
    section = (config.get('client') or {}).get('signin') or {}
    if not isinstance(section, dict):
        return {}
    return {k: section[k] for k in SIGNIN_KEYS if isinstance(section.get(k), str)}


def _page(section: Dict[str, Any], key: str) -> Optional[str]:
    """A page of the host, as a path: the client prefixes the backend in dev."""
    page = section.get(key) or None
    if page is not None and not str(page).startswith('/'):
        raise ValueError(f"client.{key} '{page}' must be a path starting with '/'")
    return page


# -- The look: icon, favicon, header ------------------------------------------

# Above this an image is no longer an icon, and a data URL weighs on every /info.
IMAGE_MAX_BYTES = 64 * 1024

IMAGE_TYPES = {
    '.svg': 'image/svg+xml',
    '.png': 'image/png',
    '.ico': 'image/x-icon',
    '.jpg': 'image/jpeg',
    '.jpeg': 'image/jpeg',
    '.webp': 'image/webp',
}

IMAGE_KEYS = ('icon', 'icon_dark', 'favicon')


def read_image(app_root: Path, value: Any) -> Tuple[Optional[str], Optional[str]]:
    """An image of `client:` as a data URL, or the reason it is not one.

    Returns (data_url, problem): a missing key is (None, None), a file that
    cannot be used is (None, why), said by `check` and skipped by /info.
    """
    if not value:
        return None, None
    path = Path(app_root) / str(value)
    kind = IMAGE_TYPES.get(path.suffix.lower())
    if kind is None:
        return None, f"'{value}' is not one of {', '.join(IMAGE_TYPES)}"
    if not path.is_file():
        return None, f"no file '{path}'"
    data = path.read_bytes()
    if len(data) > IMAGE_MAX_BYTES:
        return None, (f"'{value}' is {len(data) // 1024} KB, over the "
                      f"{IMAGE_MAX_BYTES // 1024} KB an icon travels inline in")
    return f"data:{kind};base64,{base64.b64encode(data).decode('ascii')}", None


def header_settings(config: Dict[str, Any]) -> Dict[str, Any]:
    """`client.header`, the values of the right type only: a subtitle, a height."""
    section = (config.get('client') or {}).get('header') or {}
    if not isinstance(section, dict):
        return {}
    header: Dict[str, Any] = {}
    if isinstance(section.get('subtitle'), str):
        header['subtitle'] = section['subtitle']
    height = section.get('height')
    if isinstance(height, int) and not isinstance(height, bool) and height > 0:
        header['height'] = height
    return header


def client_look(config: Dict[str, Any], app_root: Optional[Path]) -> Dict[str, Any]:
    """What /info carries of the look: icon and favicon inline, header, theme.
    Without an application directory there is nothing to read the files from."""
    section = config.get('client') or {}
    look: Dict[str, Any] = {'header': header_settings(config), 'theme': theme_settings(config)}
    for key in IMAGE_KEYS:
        url = read_image(app_root, section.get(key))[0] if app_root else None
        look[key] = url
    return look


def look_problems(config: Dict[str, Any], app_root: Path) -> List[Tuple[str, str]]:
    """(key, problem) for every image of `client:` that /info would leave out."""
    section = config.get('client') or {}
    problems = []
    for key in IMAGE_KEYS:
        problem = read_image(app_root, section.get(key))[1]
        if problem:
            problems.append((key, problem))
    return problems


# The theme: a closed list of keys, each a token of the client.
THEME_COLORS = ('accent', 'danger', 'success', 'warning')
THEME_KEYS = ('font',) + THEME_COLORS

_COLOR = re.compile(r'#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})'
                    r'|(?:rgb|rgba|hsl|hsla|oklch|oklab)\([0-9.,%/\s-]+\)'
                    r'|[a-zA-Z]+')     # a named colour: teal, crimson
_FONT = re.compile(r"[\w\s,'\"-]+")


def _theme_value(key: str, value: Any) -> Optional[str]:
    """The value if the client can set it as it is, else None."""
    if not isinstance(value, str):
        return None
    pattern = _FONT if key == 'font' else _COLOR
    return value if pattern.fullmatch(value.strip()) else None


def _colors(section: Dict[str, Any], keys: Tuple[str, ...]) -> Dict[str, str]:
    """The keys of a theme section with a value the client can set."""
    found = {}
    for key in keys:
        value = _theme_value(key, section.get(key))
        if value is not None:
            found[key] = value.strip()
    return found


def theme_settings(config: Dict[str, Any]) -> Dict[str, Any]:
    """`client.theme`, the known keys with a usable value only; `dark` holds
    the colours of the dark palette."""
    section = (config.get('client') or {}).get('theme') or {}
    if not isinstance(section, dict):
        return {}
    theme: Dict[str, Any] = _colors(section, THEME_KEYS)
    dark = section.get('dark')
    if isinstance(dark, dict) and _colors(dark, THEME_COLORS):
        theme['dark'] = _colors(dark, THEME_COLORS)
    return theme


def _section_problems(section: Dict[str, Any], keys: Tuple[str, ...],
                      prefix: str) -> List[Tuple[str, str]]:
    problems = []
    for key, value in section.items():
        if key not in keys:
            problems.append((prefix + key, f"is not one of {', '.join(keys)}"))
        elif _theme_value(key, value) is None:
            what = 'a font family' if key == 'font' else 'a colour (a name, #hex, rgb(), hsl(), oklch())'
            problems.append((prefix + key, f"'{value}' is not {what}"))
    return problems


def theme_problems(config: Dict[str, Any]) -> List[Tuple[str, str]]:
    """(key, problem) for what of `client.theme` the client will not see."""
    section = (config.get('client') or {}).get('theme')
    if section is None:
        return []
    if not isinstance(section, dict):
        return [('theme', 'is not a mapping')]
    dark = section.get('dark')
    problems = _section_problems({k: v for k, v in section.items() if k != 'dark'},
                                 THEME_KEYS, '')
    if dark is not None:
        if isinstance(dark, dict):
            problems += _section_problems(dark, THEME_COLORS, 'dark.')
        else:
            problems.append(('dark', 'is not a mapping'))
    return problems

