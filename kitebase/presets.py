"""The prepared filters of a list: `presets` on the view.

A preset is a name and the conditions it adds to the query, in the
querybuilder's syntax; with `params` it first asks for values in a small form.

    presets:
      - id: out
        label: Out
        where: [{returned_at: [isnull]}]
      - id: member
        label: Of a member
        where: [{library_user_id: $member}, {borrowed_at: [period, $period]}]
        params:
          - {name: member, field: library_user_id}
          - {name: period, type: Period, default: this_month}

A parameter with `field` is that column of the view's model (type, label,
foreign key: the form shows the same lookup as a record form); `type: Period`
is a choice among the periods the querybuilder knows. A parameter left empty
takes its conditions out of the preset, as an incomplete rule does.

The server turns `params` into the form the client opens (`form`, `values`),
so the client builds nothing from a model; the substitution of `$name` in
`where` is the client's, which has the typed values. The view's `preset`
names the one active when the list opens.
"""
from typing import Any, Callable, Dict, Iterator, List, Set

from kitebase.querybuilder import PERIODS

PERIOD = 'Period'

# The words of the periods, English keys translated on the way out
PERIOD_LABELS = {
    'today': 'Today', 'yesterday': 'Yesterday',
    'this_week': 'This week', 'last_week': 'Last week',
    'this_month': 'This month', 'last_month': 'Last month',
    'this_year': 'This year', 'last_year': 'Last year',
}

# The `$` names the client resolves from the session (contextTokens.ts): a
# preset may use them beside its own parameters.
CONTEXT_TOKENS = ('op_date', 'user_id')


def period_choices() -> List[Dict[str, str]]:
    return [{'value': p, 'label': PERIOD_LABELS[p]} for p in PERIODS]


def fill(app: Any, content: Dict[str, Any],
         field_of_column: Callable[[Any], Dict[str, Any]]) -> None:
    """
    Give every preset with parameters the form that asks for them.
    `field_of_column` is the form field a column describes (pages.field_from_column).
    """
    presets = content.get('presets')
    source = content.get('source')
    model = source.get('model') if isinstance(source, dict) else None
    table = app.tables.get(model) if model else None
    if not isinstance(presets, list):
        return
    for preset in presets:
        if not isinstance(preset, dict) or not isinstance(preset.get('params'), list):
            continue
        fields, values = [], {}
        for param in preset.pop('params'):
            if not isinstance(param, dict) or not param.get('name'):
                continue
            fields.append(_param_field(table, param, field_of_column))
            if param.get('default') is not None:
                values[param['name']] = param['default']
        preset['form'] = {
            'type': 'form', 'presentation': 'dialog', 'source': {},
            'layout': [{'type': 'section', 'id': 'params', 'fields': fields}],
        }
        preset['values'] = values


def _param_field(table: Any, param: Dict[str, Any],
                 field_of_column: Callable[[Any], Dict[str, Any]]) -> Dict[str, Any]:
    """The form field of one parameter: the column's, or one of its own type."""
    declared = {k: v for k, v in param.items() if k not in ('field', 'default')}
    column = _column(table, param.get('field'))
    # A question is read by its label: the parameter's, the column's, or the
    # name made readable as the filter editor does (library_user_id: Library user)
    declared.setdefault('label', (column.attributes.get('label') if column is not None else None)
                        or _readable(column.name if column is not None else param['name']))
    if column is not None:
        base = field_of_column(column)
        # The column's rules for a record do not bind a question: nothing is
        # required unless the preset says so, and no default is the column's.
        for key in ('required', 'default', 'readonly', 'primary_key', 'autoincrement'):
            base.pop(key, None)
        return {**base, **declared}
    if param.get('type') == PERIOD:
        # Left empty, the period takes its condition out: every date
        return {'type': 'String', 'choices': period_choices(), 'placeholder': 'Any date',
                **declared}
    return declared


def _readable(name: str) -> str:
    text = name[:-3] if name.endswith('_id') else name
    text = text.replace('_', ' ')
    return text[:1].upper() + text[1:]


def _column(table: Any, name: Any) -> Any:
    if table is None or not isinstance(name, str):
        return None
    return next((c for c in table.effective_columns if c.name == name), None)


# ── Checks ───────────────────────────────────────────────────────────────────

def check(view: Dict[str, Any], table: Any, path: str) -> Iterator[tuple]:
    """
    (severity, code, path, message) for what would break a preset: an id twice
    (the active one is chosen by id), a parameter on a column the model lacks,
    a `$name` in the conditions that no parameter declares (the query would
    compare with the text '$name'), an unknown period, an active preset that
    does not exist. An error each: the preset does not work without the fix.
    """
    presets = view.get('presets')
    active = view.get('preset')
    if presets is None:
        if active:
            yield ('error', 'preset-unknown', f'{path}.preset',
                   f"preset '{active}' is active but the view declares no presets")
        return
    if not isinstance(presets, list):
        yield ('error', 'presets-not-list', f'{path}.presets', "presets must be a list")
        return
    columns = {c.name for c in table.effective_columns} if table is not None else None
    ids: Set[str] = set()
    for i, preset in enumerate(presets):
        if not isinstance(preset, dict):
            continue
        pid = preset.get('id')
        here = f'{path}.presets[{pid or i}]'
        if not pid:
            yield ('error', 'preset-id', here, "a preset needs an id")
        elif pid in ids:
            yield ('error', 'preset-id', here, f"preset id '{pid}' is declared twice")
        ids.add(pid)
        names: Set[str] = set()
        for param in preset.get('params') or []:
            if not isinstance(param, dict) or not param.get('name'):
                yield ('error', 'preset-param', f'{here}.params', "a parameter needs a name")
                continue
            names.add(param['name'])
            field = param.get('field')
            if field is not None and columns is not None and field not in columns:
                yield ('error', 'preset-param', f"{here}.params[{param['name']}]",
                       f"field '{field}' not found in table '{table.name}'")
            if field is None and not param.get('type'):
                yield ('error', 'preset-param', f"{here}.params[{param['name']}]",
                       "a parameter needs a field of the model or a type")
            if (param.get('type') == PERIOD and param.get('default') is not None
                    and param['default'] not in PERIODS):
                yield ('error', 'preset-period', f"{here}.params[{param['name']}]",
                       f"unknown period '{param['default']}': one of {', '.join(PERIODS)}")
        if not preset.get('where'):
            yield ('error', 'preset-where', here, "a preset needs its conditions in `where`")
        for token in _tokens(preset.get('where')):
            if token not in names and token not in CONTEXT_TOKENS and not token.startswith('ctx.'):
                yield ('error', 'preset-token', f'{here}.where',
                       f"'${token}' is neither a parameter of the preset nor a context token")
        for period in _periods(preset.get('where')):
            if not period.startswith('$') and period not in PERIODS:
                yield ('error', 'preset-period', f'{here}.where',
                       f"unknown period '{period}': one of {', '.join(PERIODS)}")
    if active and active not in ids:
        yield ('error', 'preset-unknown', f'{path}.preset',
               f"preset '{active}' is active but not declared in presets")


def _tokens(obj: Any) -> Iterator[str]:
    if isinstance(obj, str) and obj.startswith('$'):
        yield obj[1:]
    elif isinstance(obj, list):
        for item in obj:
            yield from _tokens(item)
    elif isinstance(obj, dict):
        for value in obj.values():
            yield from _tokens(value)


def _periods(obj: Any) -> Iterator[str]:
    """The names given to the `period` operator, at any depth."""
    if isinstance(obj, list):
        if len(obj) == 2 and obj[0] == 'period' and isinstance(obj[1], str):
            yield obj[1]
            return
        for item in obj:
            yield from _periods(item)
    elif isinstance(obj, dict):
        for value in obj.values():
            yield from _periods(value)
