"""
Tables that are trees, and what a filter means by "under" a node.

A table that is a tree says so at its top level, naming the column that points
to the parent, a foreign key to the table itself:

    ProductCategory:
      tree: parent_id

From then on the core knows three things about it:

- the operator `under` of the querybuilder, on any foreign key to the table and
  on the table's own key: `{"category_id": ["under", 3]}` matches 3 and every
  node below it, at any depth. Whoever points at the tree declares nothing;
- a write that would put a node under itself, or under one of its own
  descendants, is refused, on every port that judges the rules of a table;
- the client is told (`tree` in the table schema), and offers "under" wherever
  it filters on the table.

What "under" stands for is a strategy, registered by table. The one `tree`
brings is a recursive CTE on the parent column, which expands the nodes asked
for into their subtrees inside the query. A tree is a small table: the CTE walks
the tree alone, and the table that points at it, however large, filters with an
IN on its own foreign key, which wants an index like any other filter.

Other shapes register their own strategy: a code that encodes the position
(`0101` and everything that starts with it), a bill of materials, where a part
sits under many parents, a hierarchy that changes over time and is read at a
date:

    def accounts_by_prefix(model, keys):
        ...                                  # a select of the keys under `keys`

    register_expansion('Account', accounts_by_prefix)
"""
from typing import Any, Callable, Iterable, List, Optional

from sqlalchemy import inspect, select
from sqlalchemy.orm import aliased
from sqlalchemy.sql import Select

import kitebase.utils
from kitebase.i18n import _
from kitebase.registry import Registry, caller

# expand(model_class, keys) -> a select of one column: the keys that `keys`
# stand for, themselves included.
Expansion = Callable[[Any, List[Any]], Select]

_EXPANSIONS: Registry[Expansion] = Registry('tree_expansions', 'tree expansion of table')

# Enough for any tree a person keeps by hand; a deeper walk means the data
# already holds a loop, which the walk then reports instead of following.
_MAX_DEPTH = 1000


def register_expansion(table: str, expand: Expansion) -> None:
    """Make `[under, keys]` on `table`, a model name, mean what `expand` answers.

    `expand(model_class, keys)` returns a select of the keys under `keys`, those
    included. It takes the place of the CTE a `tree` declaration brings, and
    gives "under" to a table that declares none.
    """
    _EXPANSIONS.add(table, expand, owner=caller())


def declared(table: Any) -> Optional[str]:
    """The parent column a table definition names in `tree`, or None."""
    value = (getattr(table, 'attributes', None) or {}).get('tree')
    return value if isinstance(value, str) and value else None


def parent_column(table_name: str) -> Optional[str]:
    """The parent column of the table named `table_name`, when it is a tree."""
    app = kitebase.utils.get_app()
    table = (getattr(app, 'tables', None) or {}).get(table_name) if app else None
    return declared(table) if table is not None else None


def expansion(model_class: Any) -> Optional[Expansion]:
    """What `under` means on `model_class`: its registered strategy, the CTE of
    its `tree` declaration, or None when it is neither."""
    registered = _EXPANSIONS.get(model_class.__name__)
    if registered is not None:
        return registered
    parent = parent_column(model_class.__name__)
    if parent is None:
        return None
    return lambda model, keys: subtree(model, parent, keys)


def _key_attribute(model_class: Any) -> str:
    mapper = inspect(model_class)
    if len(mapper.primary_key) != 1:
        raise ValueError(f"A tree needs a single-column key, which "
                         f"{model_class.__name__} has not")
    return mapper.get_property_by_column(mapper.primary_key[0]).key


def subtree(model_class: Any, parent: str, keys: Iterable[Any]) -> Select:
    """The keys of `keys` and of every node below them, as a select.

    A recursive CTE: the nodes asked for, then their children, then theirs.
    UNION rather than UNION ALL, so that a loop already in the data ends the
    walk instead of running it forever.
    """
    key = _key_attribute(model_class)
    start = select(getattr(model_class, key).label('id')).where(
        getattr(model_class, key).in_(list(keys)))
    nodes = start.cte(f'{model_class.__tablename__}_subtree', recursive=True)
    child = aliased(model_class)
    nodes = nodes.union(
        select(getattr(child, key)).where(getattr(child, parent) == nodes.c.id))
    return select(nodes.c.id)


def refuse_loop(ctx: Any) -> None:
    """The rule every tree gets: a node is never moved under itself.

    Only a change of parent is looked at, and only on an update: a new node has
    no descendants yet. The walk goes up from the new parent; finding the node
    on the way means the move would close a loop.
    """
    if ctx.mode != 'update':
        return
    parent = parent_column(ctx.table)
    new_parent = ctx.record.get(parent) if parent else None
    if new_parent is None:
        return
    if ctx.original is not None and ctx.original.get(parent) == new_parent:
        return
    model = kitebase.utils.get_app().find_model_class(ctx.table)
    key = _key_attribute(model)
    node = ctx.record.get(key)
    current, steps = new_parent, 0
    while current is not None:
        if str(current) == str(node) or steps > _MAX_DEPTH:
            ctx.stay(_('A node cannot be placed under itself or under one of its descendants'))
        current = ctx.session.scalar(
            select(getattr(model, parent)).where(getattr(model, key) == current))
        steps += 1


def make_issue(severity: str, code: str, path: str, message: str) -> Any:
    """An issue in the format of kitebase.diagnostics, which sits above this module."""
    return {'severity': severity, 'code': code, 'path': path, 'message': message,
            'plugin': None}


def diagnose(app: Any) -> List[Any]:
    """A `tree` that names no foreign key to its own table gives a filter that
    cannot expand: said here, by name, rather than as an error at the first query."""
    issues: List[Any] = []
    for name, table in (getattr(app, 'tables', None) or {}).items():
        value = (getattr(table, 'attributes', None) or {}).get('tree')
        if value is None:
            continue
        path = f'tables.{name}.tree'
        parent = declared(table)
        col = next((c for c in table.effective_columns if c.name == parent), None) if parent else None
        fk = col.attributes.get('foreign_key') if col is not None else None
        target = fk['table'] if fk and 'table' in fk else None
        if target is None or getattr(target, 'name', None) != name:
            issues.append(make_issue(
                'error', 'tree-parent', path,
                f"tree names the parent column, a foreign key of {name} to itself; "
                f"{value!r} is not one"))
    return issues
