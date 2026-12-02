"""The prepared filters of a list (kitebase.presets): the form built from the
parameters, and the checks that refuse a preset that could not work."""
from types import SimpleNamespace

from kitebase import presets


class Col:
    def __init__(self, name, **attributes):
        self.name = name
        self.attributes = attributes


LOAN = SimpleNamespace(name='Loan', ref_sets={}, attributes={}, state=None, effective_columns=[
    Col('id', type='ID', primary_key=True, autoincrement=True),
    Col('returned_at', type='DateTime', nullable=True),
    Col('library_user_id', label='Member', nullable=False,
        foreign_key={'target': 'LibraryUser', 'field': 'id'}),
])
APP = SimpleNamespace(tables={'Loan': LOAN})


def view(*items, active=None):
    v = {'type': 'table', 'source': {'model': 'Loan'}, 'presets': list(items)}
    if active:
        v['preset'] = active
    return v


MEMBER = {'id': 'member', 'label': 'Of a member',
          'where': [{'library_user_id': '$member'}, {'returned_at': ['period', '$period']}],
          'params': [{'name': 'member', 'field': 'library_user_id'},
                     {'name': 'period', 'type': 'Period', 'default': 'this_month'}]}


def test_fill_turns_params_into_a_dialog_form():
    v = view({'id': 'out', 'where': [{'returned_at': ['isnull']}]}, dict(MEMBER))
    from kitebase.pages import field_from_column
    presets.fill(APP, v, field_from_column)
    out, member = v['presets']
    assert 'form' not in out
    assert 'params' not in member
    assert member['values'] == {'period': 'this_month'}
    assert member['form']['presentation'] == 'dialog'
    who, period = member['form']['layout'][0]['fields']
    # The column's lookup, without the column's rules for a record
    assert who['name'] == 'member'
    assert who['foreign_key'] == {'target': 'LibraryUser', 'field': 'id'}
    assert who['label'] == 'Member'
    assert period['label'] == 'Period'
    assert period['placeholder'] == 'Any date'
    assert 'required' not in who
    assert [c['value'] for c in period['choices']][:3] == ['today', 'yesterday', 'this_week']


def issues(v):
    return [(code, message) for _, code, _, message in presets.check(v, LOAN, 'views.loans')]


def test_a_correct_preset_says_nothing():
    assert issues(view(dict(MEMBER), active='member')) == []


def test_check_refuses_what_would_break():
    found = issues(view(
        {'id': 'a', 'where': [{'returned_at': '$who'}]},
        {'id': 'a', 'where': [{'returned_at': ['period', 'next_month']}]},
        {'id': 'b', 'where': [{'x': 1}], 'params': [{'name': 'p', 'field': 'ghost'}]},
        {'id': 'c'},
        active='nope'))
    codes = [code for code, _ in found]
    assert codes == ['preset-token', 'preset-id', 'preset-period', 'preset-param',
                     'preset-where', 'preset-unknown']


def test_context_tokens_are_allowed():
    assert issues(view({'id': 'mine', 'where': [{'library_user_id': '$user_id'}]})) == []


def test_check_finds_an_unknown_active_preset_behind_a_ref():
    from kitebase.diagnostics import run_checks
    from kitebase.plugins import PluginsManager
    pm = PluginsManager()
    pm.merge_dicts({
        'pages': {'loans': {'content': {'$ref': 'views.loans'}},
                  'out': {'content': {'$ref': 'views.loans', 'preset': 'gone'}}},
        'views': {'loans': {'type': 'table', 'source': {'model': 'Loan'},
                            'presets': [{'id': 'out', 'where': [{'returned_at': ['isnull']}]}]}},
    }, 'library')
    app = SimpleNamespace(plugins=pm, tables={'Loan': LOAN}, find_model_class=lambda n: None)
    codes = [i['code'] for i in run_checks(app) if i['severity'] == 'error']
    assert codes == ['preset-unknown']
