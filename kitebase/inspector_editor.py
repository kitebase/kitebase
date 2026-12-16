"""
The editor the inspector opens files in: a choice of the person, not of the project.

It is in a file of theirs, written by the page of the inspector and good for every
project, with an exception for the projects that want another:

    # ~/.config/kitebase/inspector.yaml, on Windows %APPDATA%\\kitebase\\inspector.yaml
    editor: vscodium
    projects:
      /home/ann/work/shop: pycharm

A choice is a name of EDITORS, `copy` (the path and the line, for an editor of the
terminal), or a link of one's own, as `myeditor://open?file={file}&line={line}`. It is
only ever a link the browser is given: nothing here runs a program.
"""
import os
import re
from pathlib import Path
from typing import Any, Dict, Optional

import yaml

# The links each editor answers to once it is installed. `{file}` is the path with
# its slashes forward, `{line}` the line.
EDITORS: Dict[str, Dict[str, str]] = {
    'vscode': {'label': 'VS Code', 'link': 'vscode://file/{file}:{line}'},
    'vscodium': {'label': 'VSCodium', 'link': 'vscodium://file/{file}:{line}'},
    'cursor': {'label': 'Cursor', 'link': 'cursor://file/{file}:{line}'},
    'windsurf': {'label': 'Windsurf', 'link': 'windsurf://file/{file}:{line}'},
    'zed': {'label': 'Zed', 'link': 'zed://file/{file}:{line}'},
    'pycharm': {'label': 'PyCharm', 'link': 'pycharm://open?file={file}&line={line}'},
    'idea': {'label': 'IntelliJ IDEA', 'link': 'idea://open?file={file}&line={line}'},
}
DEFAULT = 'vscode'
COPY = 'copy'

_LINK = re.compile(r'^([a-z][a-z0-9+.-]*)://\S*$')
# A browser gives these a meaning of its own: never an editor.
_NOT_EDITORS = ('javascript', 'data', 'vbscript', 'blob', 'about', 'http', 'https', 'file')


def check(choice: Any) -> str:
    """The choice, if it is one; ValueError with the way out otherwise."""
    if choice == COPY or choice in EDITORS:
        return choice
    found = _LINK.match(choice) if isinstance(choice, str) and len(choice) < 500 else None
    if not found or found.group(1) in _NOT_EDITORS or '{file}' not in choice:
        raise ValueError(f"an editor is one of {', '.join([*EDITORS, COPY])}, or a link with "
                         "{file} in it, as myeditor://open?file={file}&line={line}")
    return choice


def settings_path() -> Path:
    """Where this person keeps the choice, on this system."""
    if os.name == 'nt':
        base = Path(os.environ.get('APPDATA') or Path.home() / 'AppData/Roaming')
    else:
        base = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config')
    return base / 'kitebase' / 'inspector.yaml'


def _read() -> Dict[str, Any]:
    try:
        data = yaml.safe_load(settings_path().read_text(encoding='utf-8'))
    except (OSError, yaml.YAMLError):
        return {}
    return data if isinstance(data, dict) else {}


def _valid(choice: Any) -> Optional[str]:
    try:
        return check(choice)
    except ValueError:          # written by hand, and wrong: as if it were not there
        return None


def _of_project(data: Dict[str, Any], root: Path) -> Optional[str]:
    projects = data.get('projects')
    for path, choice in (projects.items() if isinstance(projects, dict) else ()):
        if Path(str(path)).expanduser().resolve() == root.resolve():
            return _valid(choice)
    return None


def current(root: Path) -> Dict[str, Any]:
    """The editor for the project at `root`, and what the page offers."""
    data = _read()
    everywhere, here = _valid(data.get('editor')), _of_project(data, root)
    return {'choice': here or everywhere or DEFAULT, 'here': here is not None,
            'everywhere': everywhere or DEFAULT, 'path': str(settings_path()),
            'editors': [{'id': name, **e} for name, e in EDITORS.items()]}


def choose(root: Path, choice: Any, here: bool = False) -> Dict[str, Any]:
    """Keep the choice: for every project, or with `here` for this one only. One for
    every project takes the exception of this one away."""
    choice = check(choice)
    data = _read()
    projects = data.get('projects') if isinstance(data.get('projects'), dict) else {}
    projects = {p: c for p, c in projects.items() if Path(str(p)).expanduser().resolve() != root.resolve()}
    if here:
        projects[str(root.resolve())] = choice
    else:
        data['editor'] = choice
    data.pop('projects', None)
    if projects:
        data['projects'] = projects
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('# Written by the page of `kitebase inspector`.\n'
                    + yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding='utf-8')
    return current(root)
