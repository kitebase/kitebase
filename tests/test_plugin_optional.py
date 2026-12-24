"""The modules a plugin declares under `optional`: they exist only alongside
another plugin, which the application chooses whether to load.

    optional:
      reports: [phonebook]    # imported only if the app loads reports

What is covered: the other plugin absent leaves the module dormant and is not
pulled in; present, it orders first like a dependency and the module loads; a
misspelt module or a malformed declaration is an error; and on the page, a
command whose endpoint was never registered is dropped.
"""
import pytest
import yaml

from kitebase.pages import load_page, strip_meta
from kitebase.plugins import PluginsManager


def plugin(root, name, config=None, modules=()):
    folder = root / name
    folder.mkdir(parents=True)
    (folder / 'config.yaml').write_text(yaml.safe_dump({'name': name, **(config or {})}), encoding='utf-8')
    for module in modules:
        (folder / f'{module}.py').write_text('', encoding='utf-8')


def load(tmp_path, monkeypatch, optional, with_reports=True):
    """An app with `partners`, declaring `optional`, and maybe `reports`."""
    plugin(tmp_path / 'plugins', 'partners', {'optional': optional},
           modules=['model', 'phonebook'])
    # In a root of its own, listed second: discovered after partners, so only
    # `optional` can order it first.
    plugin(tmp_path / 'more', 'reports', modules=['registry'])

    roots = ['plugins'] + ([{'path': 'more', 'include': ['reports']}] if with_reports else [])
    cfg = tmp_path / 'config.yaml'
    cfg.write_text(yaml.safe_dump({'name': 'test', 'plugins': roots}), encoding='utf-8')
    monkeypatch.chdir(tmp_path)

    pm = PluginsManager()
    pm.load_config(str(cfg))
    pm.load_plugins()
    return pm


def sources(pm):
    return [f'{p.parent.name}.{p.stem}' for p in pm.get_sources()]


def codes(pm):
    return [i['code'] for i in pm.issues]


# ── The loader ────────────────────────────────────────────────────────────────

def test_without_the_other_plugin_the_module_is_dormant(tmp_path, monkeypatch):
    pm = load(tmp_path, monkeypatch, {'reports': ['phonebook']}, with_reports=False)

    assert 'reports' not in pm.plugins       # not pulled in, as depends_on would
    assert sources(pm) == ['partners.model']
    assert codes(pm) == []


def test_with_the_other_plugin_the_module_loads_after_it(tmp_path, monkeypatch):
    """Ordered like a dependency, whatever order the disk gives."""
    pm = load(tmp_path, monkeypatch, {'reports': ['phonebook']})

    assert pm.sorted == ['reports', 'partners']
    assert sorted(sources(pm)[1:]) == ['partners.model', 'partners.phonebook']
    assert sources(pm)[0] == 'reports.registry'


def test_a_plugin_the_app_does_not_include_stays_out(tmp_path, monkeypatch):
    """Found in a root but not asked for: `optional` does not pull it in."""
    root = tmp_path / 'plugins'
    plugin(root, 'partners', {'optional': {'reports': ['phonebook']}},
           modules=['model', 'phonebook'])
    plugin(root, 'reports', modules=['registry'])
    cfg = tmp_path / 'config.yaml'
    cfg.write_text(yaml.safe_dump({'name': 'test', 'plugins': [
        {'path': 'plugins', 'include': ['partners']}]}), encoding='utf-8')
    monkeypatch.chdir(tmp_path)
    pm = PluginsManager()
    pm.load_config(str(cfg))
    pm.load_plugins()

    assert list(pm.plugins) == ['partners']
    assert sources(pm) == ['partners.model']


@pytest.mark.parametrize('loaded, imported', [
    (['reports'], False),
    (['reports', 'email'], True),
])
def test_a_module_under_two_plugins_needs_both(tmp_path, monkeypatch, loaded, imported):
    plugin(tmp_path / 'plugins', 'partners',
           {'optional': {'reports': ['invoice_mail'], 'email': ['invoice_mail']}},
           modules=['model', 'invoice_mail'])
    for name in ('reports', 'email'):
        plugin(tmp_path / 'more', name)
    cfg = tmp_path / 'config.yaml'
    cfg.write_text(yaml.safe_dump({'name': 'test', 'plugins': [
        'plugins', {'path': 'more', 'include': loaded}]}), encoding='utf-8')
    monkeypatch.chdir(tmp_path)
    pm = PluginsManager()
    pm.load_config(str(cfg))
    pm.load_plugins()

    assert ('partners.invoice_mail' in sources(pm)) is imported
    assert codes(pm) == []


def test_a_module_the_plugin_does_not_have_is_an_error(tmp_path, monkeypatch):
    """A misspelt name would otherwise leave the real module loading always."""
    pm = load(tmp_path, monkeypatch, {'reports': ['phonbook']}, with_reports=False)

    [issue] = pm.issues
    assert issue['severity'] == 'error'
    assert issue['code'] == 'optional-unknown-module'
    assert issue['plugin'] == 'partners'
    assert "no module 'phonbook.py'" in issue['message']


@pytest.mark.parametrize('optional', [
    ['reports'],                     # a list, not a mapping
    {'reports': 'phonebook'},        # a string, not a list
    {'reports': [{'name': 'phonebook'}]},
])
def test_a_malformed_declaration_is_an_error(tmp_path, monkeypatch, optional):
    pm = load(tmp_path, monkeypatch, optional)

    assert codes(pm) == ['optional-malformed']


# ── The page ──────────────────────────────────────────────────────────────────

class FakeDispatcher:
    def __init__(self, *names):
        self.endpoints = {name: None for name in names}


class FakeApp:
    def __init__(self, pm, dispatcher):
        self.plugins = pm
        self.dispatcher = dispatcher
        self.tables = {}


def page_with_commands(dispatcher):
    pm = PluginsManager()
    pm.config = {}
    pm.merge_dicts({'pages': {'partner_list': {'content': {
        'type': 'table', 'source': {'model': 'Partner'},
        'navigator': {'commands': [
            {'id': 'archive', 'endpoint': 'archivable'},
            {'id': 'print', 'endpoint': 'reports.print'},
            {'id': 'refresh'},       # no endpoint: the client's own
        ]},
    }}}}, 'bench')
    page = strip_meta(load_page(FakeApp(pm, dispatcher), 'partner_list'))
    return [c['id'] for c in page['content']['navigator']['commands']]


def test_a_command_whose_endpoint_is_not_registered_is_dropped():
    assert page_with_commands(FakeDispatcher('archivable')) == ['archive', 'refresh']


def test_a_registered_endpoint_keeps_its_command():
    assert page_with_commands(FakeDispatcher('archivable', 'reports.print')) == \
        ['archive', 'print', 'refresh']


def test_nothing_loaded_is_nothing_to_compare_with():
    assert page_with_commands(None) == ['archive', 'print', 'refresh']


# ── check ─────────────────────────────────────────────────────────────────────

class Declarer:
    def __init__(self, config):
        self.config = config


def unknown_endpoints(optional, loaded=(), registered=('archivable',)):
    """What `check` says of the Print and Archive commands declared by demo_ui."""
    pm = PluginsManager()
    pm.config = {}
    pm.plugins = {'demo_ui': Declarer({'optional': optional}),
                  **{name: Declarer({}) for name in loaded}}
    pm.merge_dicts({'views': {'partner_table': {
        'type': 'table', 'source': {'model': 'Partner'},
        'navigator': {'commands': [
            {'id': 'archive', 'endpoint': 'archivable'},
            {'id': 'print', 'endpoint': 'reports.print'},
        ]},
    }}}, 'demo_ui')
    app = FakeApp(pm, FakeDispatcher(*registered))
    from kitebase.diagnostics import run_checks
    return [(i['severity'], i['path'], i['plugin']) for i in run_checks(app)
            if i['code'] == 'command-endpoint-unknown']


def test_an_endpoint_of_an_optional_plugin_not_loaded_is_expected():
    assert unknown_endpoints({'reports': ['phonebook']}) == []


def test_an_unknown_endpoint_is_a_warning():
    """A misspelt name: the button would vanish without a word."""
    assert unknown_endpoints({}) == [
        ('warning', 'views.partner_table.navigator.commands[print].endpoint', 'demo_ui')]


def test_with_the_optional_plugin_loaded_its_endpoint_must_be_there():
    """reports is there, so reports.print missing is not its absence."""
    assert len(unknown_endpoints({'reports': ['phonebook']}, loaded=['reports'])) == 1


# ── The buttons inside a field ────────────────────────────────────────────────

RATE = {'id': 'today', 'label': 'Rate of the day', 'endpoint': 'rates.today'}


def form_with(field, *registered, others=()):
    pm = PluginsManager()
    pm.config = {}
    pm.plugins = {'demo_ui': Declarer({})}
    for plugin, buttons in (('demo_ui', field), *others):
        pm.merge_dicts({'pages': {'rate_form': {'content': {
            'type': 'form', 'layout': [{'id': 'main', 'type': 'section', 'fields': [
                {'name': 'rate', **buttons}]}]}}}}, plugin)
    return FakeApp(pm, FakeDispatcher(*registered))


def button_issues(field, *registered):
    from kitebase.diagnostics import run_checks
    return [i['code'] for i in run_checks(form_with(field, *registered))
            if 'button' in i['code'] or i['code'] == 'command-endpoint-unknown']


def shown_buttons(app):
    page = strip_meta(load_page(app, 'rate_form'))
    return [(b['id'], b['label']) for b in page['content']['layout'][0]['fields'][0]['buttons']]


def test_a_button_goes_with_its_endpoint_and_takes_a_label_from_its_id():
    field = {'buttons': [RATE, {'id': 'round_up', 'endpoint': 'rates.round'}]}
    assert shown_buttons(form_with(field, 'rates.today')) == [('today', 'Rate of the day')]
    assert [b[0] for b in shown_buttons(form_with(field, 'rates.today', 'rates.round'))] == \
        ['today', 'round_up']


def test_a_plugin_adds_a_button_before_that_of_another():
    calculator = {'id': 'calculator', 'label': 'Calculator', 'endpoint': 'calc', '$before': 'today'}
    app = form_with({'buttons': [RATE]}, 'rates.today', 'calc',
                    others=[('calc', {'buttons': [calculator]})])
    assert [b[0] for b in shown_buttons(app)] == ['calculator', 'today']


def test_check_says_what_is_wrong_with_a_button():
    assert button_issues({'buttons': [RATE]}, 'rates.today') == []
    assert button_issues({'buttons': [RATE]}) == ['command-endpoint-unknown']
    assert button_issues({'buttons': RATE}, 'rates.today') == ['field-buttons-list']
    assert button_issues({'buttons': [{'label': 'Rate'}]}) == ['field-button-incomplete']
    for field in ({'widget': 'date'}, {'choices': [{'value': 1}]}):
        assert button_issues({**field, 'buttons': [RATE]}, 'rates.today') == ['field-buttons-hidden']
    assert button_issues({'widget': 'currency', 'buttons': [RATE]}, 'rates.today') == []


def test_a_registered_endpoint_says_nothing():
    assert unknown_endpoints({}, registered=('archivable', 'reports.print')) == []
