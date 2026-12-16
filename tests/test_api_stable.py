"""What an application may rely on does not disappear unnoticed.

The keys of the YAML, the operations of the dispatcher and the commands of the
CLI are pinned in `golden/api.json`. Adding is free and passes; a name that goes
away fails here, and is either put back or told in the CHANGELOG under
"Upgrading". The snapshot is taken again at each release, and after a removal
that was decided:

    KITEBASE_API_UPDATE=1 python -m pytest tests/test_api_stable.py

Names only: a key that keeps its name and changes its meaning is not seen here.
"""
import argparse
import json
import os
from pathlib import Path

from kitebase import catalog, vocabulary
from kitebase.cli import make_parser
from kitebase.endpoints import _ENDPOINTS

SNAPSHOT = Path(__file__).parent / 'golden' / 'api.json'


def commands() -> dict:
    """Each command with its options; a positional argument by its name."""
    return {
        name: sorted(option for action in parser._actions
                     if not isinstance(action, argparse._HelpAction)
                     for option in (action.option_strings or [action.dest]))
        for name, parser in make_parser().commands.choices.items()}


def current() -> dict:
    forms = catalog.load()
    return {
        'yaml': {path: keys if keys == vocabulary.OPEN else sorted(keys)
                 for path, keys in vocabulary.load().items()},
        'forms': {form: sorted(catalog.keys_of(forms, form)) for form in forms['forms']},
        # The core's own: other tests may have loaded plugins in this process
        'endpoints': sorted(name for name, fn in _ENDPOINTS.items()
                            if fn.__module__.startswith('kitebase.')),
        'commands': commands(),
    }


def gone(old, new, path: str = '') -> list:
    """The names of `old` that `new` lacks. An open map (`*`) accepts any key,
    so a closed list that opens loses nothing."""
    if new == vocabulary.OPEN:
        return []
    if old == vocabulary.OPEN:
        return [f'{path}: no longer open to any key']
    if isinstance(old, dict):
        return [line for key, value in old.items()
                for line in (gone(value, new[key], f'{path}/{key}') if key in new
                             else [f'{path}/{key}'])]
    return [f'{path}: {name}' for name in old if name not in new]


def test_nothing_an_application_uses_has_gone():
    if os.environ.get('KITEBASE_API_UPDATE'):
        SNAPSHOT.write_text(json.dumps(current(), indent=1, sort_keys=True) + '\n',
                            encoding='utf-8')
    missing = gone(json.loads(SNAPSHOT.read_text(encoding='utf-8')), current())
    assert not missing, 'gone since the last release:\n  ' + '\n  '.join(missing)


def test_a_removal_is_named_and_an_addition_passes():
    old = {'yaml': {'pages.*': ['help', 'title']}, 'endpoints': ['db']}
    new = {'yaml': {'pages.*': ['icon', 'title'], 'menus.*': ['label']}, 'endpoints': ['db', 'query']}
    assert gone(old, new) == ['/yaml/pages.*: help']


def test_opening_a_map_loses_nothing_and_closing_one_does():
    assert gone({'a': ['x']}, {'a': vocabulary.OPEN}) == []
    assert gone({'a': vocabulary.OPEN}, {'a': ['x']}) == ['/a: no longer open to any key']
