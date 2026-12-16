"""The commands a plugin brings to the command line.

What has to hold: the docstring is the help, the arguments are the command's own,
a name belongs to the module that took it, and a command asks for the database
only when it says so.
"""
import pytest

from kitebase import commands
from kitebase.cli import make_parser
from kitebase.commands import command, run
from kitebase.registry import Registry


@pytest.fixture(autouse=True)
def registry(monkeypatch):
    monkeypatch.setattr(commands, '_COMMANDS', Registry('test commands'))
    yield commands._COMMANDS
    from kitebase import registry as module
    module._CATALOG.pop('test commands', None)


def test_a_command_runs_with_its_own_arguments(capsys):
    @command('greet', arguments=lambda p: p.add_argument('--name', default='you'))
    def greet(app, args):
        """Say hello."""
        return f'{app}: hello {args.name}'

    args = make_parser().parse_args(['run', 'greet', '--name', 'Ann'])
    run('shop', args.name, args.rest)
    assert capsys.readouterr().out == 'shop: hello Ann\n'


def test_without_a_name_they_are_listed(capsys):
    run(None, None, [])
    assert 'bring no command' in capsys.readouterr().out

    @command('greet')
    def greet(app, args):
        """Say hello.

        Politely."""
    run(None, None, [])
    assert capsys.readouterr().out == 'greet   Say hello.\n'


def test_an_unknown_one_names_those_there_are():
    command('greet')(lambda app, args: None)
    with pytest.raises(SystemExit, match=r"No command 'gret'.*\(greet\)"):
        run(None, 'gret', [])


def test_the_database_is_opened_only_for_who_asks(monkeypatch):
    opened = []
    monkeypatch.setattr(commands, '_open_database', opened.append)
    command('plain')(lambda app, args: None)
    command('stored', database=True)(lambda app, args: None)
    run('app', 'plain', [])
    assert opened == []
    run('app', 'stored', [])
    assert opened == ['app']
