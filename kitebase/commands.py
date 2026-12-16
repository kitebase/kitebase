"""
The commands a plugin brings to the command line.

    from kitebase.commands import command

    @command('website-css')
    def website_css(app, args):
        \"\"\"Compile the CSS of the site.\"\"\"

    kitebase run                    what the plugins of this application bring
    kitebase run website-css        one of them

The function gets the application, loaded, and its parsed arguments; what it returns is
printed. `arguments` adds them to its parser, and `database=True` opens the database
first, as it is: a command does not change the schema. A command that cannot go on
raises `SystemExit` with the words for the person.

These are for what is run by hand or by a timer. An operation the client asks for is an
endpoint, and a command of the application alone stays in its kite.py.
"""
import argparse
import importlib
import sys
from dataclasses import dataclass
from typing import Any, Callable, List, Optional

from kitebase.registry import Registry, caller


@dataclass(frozen=True)
class Command:
    name: str
    run: Callable[[Any, argparse.Namespace], Any]
    arguments: Optional[Callable[[argparse.ArgumentParser], None]]
    database: bool
    owner: str

    @property
    def help(self) -> str:
        return (self.run.__doc__ or '').strip().split('\n')[0]


_COMMANDS: Registry[Command] = Registry('commands', 'command')


def command(name: str, *, arguments: Optional[Callable[[argparse.ArgumentParser], None]] = None,
            database: bool = False) -> Callable:
    """Register the function as `kitebase run <name>`; its docstring is the help."""
    owner = caller()

    def register(fn: Callable) -> Callable:
        _COMMANDS.add(name, Command(name, fn, arguments, database, owner), owner=owner)
        return fn
    return register


def run(app: Any, name: Optional[str], rest: List[str]) -> None:
    """Run a command of the plugins of `app`, or list them when none is named."""
    if name is None:
        width = max((len(n) for n in _COMMANDS), default=0)
        print('\n'.join(f'{n:<{width}}   {c.help}' for n, c in sorted(_COMMANDS.items()))
              or 'The plugins of this application bring no command.')
        return
    found = _COMMANDS.get(name)
    if found is None:
        raise SystemExit(f"No command '{name}' in the plugins of this application "
                         f"({', '.join(sorted(_COMMANDS)) or 'they bring none'})")
    parser = argparse.ArgumentParser(prog=f'kitebase run {name}', description=found.run.__doc__)
    if found.arguments:
        found.arguments(parser)
    args = parser.parse_args(rest)
    if found.database:
        _open_database(app)
    result = found.run(app, args)
    if result is not None:
        print(result)


def _open_database(app: Any) -> None:
    root = str(app.plugins.app_root)
    if root not in sys.path:
        sys.path.insert(0, root)
    app.generate()
    app.open(importlib.import_module('model'), create_all=False)
