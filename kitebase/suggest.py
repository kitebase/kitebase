"""
The suggestions of a free-text column: values offered while typing, never a
constraint. The column declares where they come from:

    format:
      type: String
      suggest: true                       # what this column already holds

    sheet:
      suggest: [70X100, 64X88, 50X70]     # a list written here

    sheet:
      suggest:
        table: Sheet                      # the rows of a table people edit
        field: name                       # default: its display field
        history: {date: quoted_on, days: 730}

`list` and `table` are the curated values: they come first, in their order,
and a decision taken today ("from now on we write it so") wins over years of
habit. `history` follows, the values the column holds ordered by how often
they occur, counted only over the last `days` of `date` when they are given:
old habits fade by themselves. The date column is named, never guessed.

The client asks for them with the query port, so the reader's rights apply:
whoever cannot read the table gets no suggestions.
"""
from typing import Any, Dict, List, Optional

KEYS = ('list', 'table', 'field', 'history')


def declared(col: Any) -> Optional[Dict[str, Any]]:
    """The `suggest` of a column as a dict, the short forms expanded; None without one."""
    spec = col.attributes.get('suggest')
    if spec is True:
        return {'history': {}}
    if isinstance(spec, list):
        return {'list': [str(v) for v in spec]}
    if not isinstance(spec, dict):
        return None
    out: Dict[str, Any] = {}
    if isinstance(spec.get('list'), list):
        out['list'] = [str(v) for v in spec['list']]
    if isinstance(spec.get('table'), str):
        out['table'] = {'model': spec['table']}
        if isinstance(spec.get('field'), str):
            out['table']['field'] = spec['field']
    history = spec.get('history')
    if history is True:
        out['history'] = {}
    elif isinstance(history, dict):
        out['history'] = {k: history[k] for k in ('date', 'days') if k in history}
    return out or None


def client_spec(col: Any, tables: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """What the widget needs: the declaration, with the column of the curated
    table resolved (its display field unless named) and the key it is read in
    order of."""
    spec = declared(col)
    if spec is None:
        return None
    curated = spec.get('table')
    if curated:
        target = tables.get(curated['model'])
        if target is None:
            spec.pop('table')
        else:
            curated.setdefault('field', target.search_info.get('display_field'))
            pk = next((c.name for c in target.effective_columns
                       if c.attributes.get('primary_key')), None)
            if pk:
                curated['order'] = pk
    return spec


def make_issue(severity: str, code: str, path: str, message: str) -> Dict[str, Any]:
    """An issue in the format of kitebase.diagnostics, which sits above this module."""
    return {'severity': severity, 'code': code, 'path': path, 'message': message,
            'plugin': None}


def diagnose(app: Any) -> List[Dict[str, Any]]:
    """A suggest that names what is not there offers nothing, silently: say so."""
    issues = []
    tables = getattr(app, 'tables', None) or {}
    for t_name, table in tables.items():
        names = {c.name for c in table.effective_columns}
        for col in table.effective_columns:
            if 'suggest' not in col.attributes:
                continue
            path = f'tables.{t_name}.{col.name}.suggest'
            spec = declared(col)
            if spec is None:
                issues.append(make_issue(
                    'error', 'suggest-malformed', path,
                    'suggest is true, a list of values, or a map of list, table, field, history'))
                continue
            curated = spec.get('table')
            if curated:
                target = tables.get(curated['model'])
                if target is None:
                    issues.append(make_issue('error', 'suggest-table', path,
                                             f"table '{curated['model']}' does not exist"))
                else:
                    field = curated.get('field') or target.search_info.get('display_field')
                    if not field or field not in {c.name for c in target.effective_columns}:
                        issues.append(make_issue(
                            'error', 'suggest-field', path,
                            f"table '{curated['model']}' has no column '{field}': "
                            f"name it with field:"))
            history = spec.get('history') or {}
            date = history.get('date')
            if date is not None and date not in names:
                issues.append(make_issue('error', 'suggest-date', path,
                                         f"history.date: '{date}' is not a column of {t_name}"))
            days = history.get('days')
            if days is not None and (not isinstance(days, int) or days <= 0):
                issues.append(make_issue('error', 'suggest-days', path,
                                         'history.days is a whole number of days, greater than zero'))
            if days is not None and date is None:
                issues.append(make_issue('error', 'suggest-date', path,
                                         'history.days counts back from a date: name it with history.date'))
    return issues
