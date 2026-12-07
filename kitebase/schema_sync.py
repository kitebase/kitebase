"""
Schema alignment — keep the database in the shape the plugins describe.

State-based, not migration-based: there is no revision history and no version
table.  The desired state is the merged YAML schema (i.e. the metadata of the
generated model), the database is compared against it on the spot, and the
difference is either applied or reported.  Two consequences worth knowing:

  * adding or removing a plugin needs no bookkeeping — the next diff simply
    computes a different target;
  * nothing here transforms data.  A rename cannot be told apart from a drop
    plus an add, so renames, splits and merges stay manual.

What may be applied automatically is a closed list (see `_classify` and
`_constraint_changes`): create a table, add a column, add an index, widen a
type, relax a NOT NULL, shorten a string or an integer when every stored value
already fits, add a foreign key no row breaks or a unique constraint no value
repeats, change ON DELETE / ON UPDATE.  The bar is "no data is lost".
Below it, two kinds of refusal:

  * forceable: dropping a column, an index or a constraint, shortening a
    string some values do not fit.  Reported with what would be lost;
    `force=True` applies them, truncating explicitly, so the outcome is the
    same on every dialect;
  * not forceable: tightening a NOT NULL, an integer some values do not fit
    (a clamped number is a wrong one), decimals, changing a type family,
    orphans under a new foreign key, duplicates under a new unique
    constraint, a changed primary key.  Each needs a value or a conversion
    that only a human can choose, and stays manual.

What differs between engines is asked of `capabilities()`, never of a dialect
name scattered through the code: whether DDL runs in a transaction, how a
constraint is changed (in place, or by rebuilding the table as on SQLite), and
whether several NULLs fit a unique column.

Forcing is the caller's decision, never a default: `force` applies *every*
forceable change in the diff, including the ones that only look like drops
because a plugin adding columns to a shared table is not loaded.  That is why
the command line lists them and asks before running.

Alembic supplies the comparison engine and the operations (including the
move-and-copy that SQLite needs to alter a column); its versioning half is
deliberately unused, and the dependency is imported lazily so that an app that
never syncs need not install it.

Entry points:
    diff_schema()     compare database against metadata -> SchemaDiff
    format_diff()     human-readable report
    plan_sql()        the DDL a sync would run, rendered without touching the DB
    apply_diff()      run the safe subset, return the SQL executed
    check_on_startup() the deploy-time guard wired into Store.open()
"""
from __future__ import annotations

import logging
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Dict, Iterator, List, Optional, Tuple

import sqlalchemy as sa
from sqlalchemy.engine import Engine

# Verdicts
SAFE = 'safe'          # inside the closed list — db-sync applies it
REFUSED = 'refused'    # a human decides: reported with the SQL it would take
IGNORED = 'ignored'    # noise we deliberately do not track (server defaults, comments)


class SchemaOutOfDateError(RuntimeError):
    """The database does not match the schema the plugins describe."""


class AlembicMissingError(RuntimeError):
    """Alembic is needed for schema comparison but is not installed."""


def _alembic():
    """Import the three Alembic entry points, with a usable error if absent."""
    try:
        from alembic.autogenerate import compare_metadata
        from alembic.migration import MigrationContext
        from alembic.operations import Operations
    except ImportError as exc:  # pragma: no cover - depends on the environment
        raise AlembicMissingError(
            "Schema comparison needs Alembic: pip install alembic"
        ) from exc
    return compare_metadata, MigrationContext, Operations


# ── The diff ───────────────────────────────────────────────────────────────────

@dataclass
class Change:
    """One difference between the database and the schema."""
    kind: str                     # add_table, add_column, widen_type, …
    verdict: str                  # SAFE | REFUSED | IGNORED
    target: str                   # 'book' or 'book.isbn'
    description: str              # what it is, in one line
    reason: str = ''              # why it was refused
    forceable: bool = False       # refused, but applied under force=True
    sql_hint: str = ''            # the statement a human would run instead
    payload: Dict[str, Any] = field(default_factory=dict)  # what apply_diff needs

    def __str__(self) -> str:
        return f'{self.target}: {self.description}'


@dataclass
class SchemaDiff:
    """The full comparison, split by verdict."""
    changes: List[Change] = field(default_factory=list)

    @property
    def safe(self) -> List[Change]:
        return [c for c in self.changes if c.verdict == SAFE]

    @property
    def refused(self) -> List[Change]:
        return [c for c in self.changes if c.verdict == REFUSED]

    @property
    def forceable(self) -> List[Change]:
        """Refused changes that force=True would apply: each one loses data."""
        return [c for c in self.changes if c.verdict == REFUSED and c.forceable]

    @property
    def ignored(self) -> List[Change]:
        return [c for c in self.changes if c.verdict == IGNORED]

    @property
    def is_aligned(self) -> bool:
        """True when nothing but ignored noise separates database and schema."""
        return not self.safe and not self.refused


# ── Type comparison ────────────────────────────────────────────────────────────

_INT_RANK = {'SMALLINT': 1, 'INTEGER': 2, 'INT': 2, 'BIGINT': 3}


def _int_rank(type_: Any) -> int:
    name = type_.__class__.__name__.upper()
    if name in _INT_RANK:
        return _INT_RANK[name]
    if isinstance(type_, sa.BigInteger):
        return 3
    if isinstance(type_, sa.SmallInteger):
        return 1
    return 2


def _storage_type(type_: Any) -> Any:
    """
    What a type is stored as, past any decorator.

    A TypeDecorator — `CaseString`, for one — is not an instance of the type it
    stores as, so every comparison below would miss it and report a widening as
    a decision to take by hand. What it wraps is what has to hold the data;
    upper-casing a value on write does not change what fits.
    """
    while isinstance(type_, sa.types.TypeDecorator):
        type_ = getattr(type_, 'impl_instance', type_.impl)
    return type_


def _is_widening(old: Any, new: Any) -> bool:
    """
    True when the new type can hold every value the old one could.

    Only the cases worth automating are recognised; anything unrecognised is
    reported rather than applied, so a false negative costs a manual statement
    while a false positive would cost data.
    """
    old, new = _storage_type(old), _storage_type(new)

    # Enum is a String subclass but its value set is not a length — never guess.
    if isinstance(old, sa.Enum) or isinstance(new, sa.Enum):
        return False

    if isinstance(old, sa.String) and isinstance(new, sa.String):
        if new.length is None:      # unbounded (Text) holds anything
            return True
        if old.length is None:      # bounded cannot hold an unbounded column
            return False
        return new.length >= old.length

    if isinstance(old, sa.Integer) and isinstance(new, sa.Integer):
        return _int_rank(new) >= _int_rank(old)

    if isinstance(old, sa.Numeric) and isinstance(new, sa.Numeric):
        if isinstance(old, sa.Float) != isinstance(new, sa.Float):
            return False
        if new.precision is None:
            return True
        if old.precision is None:
            return False
        old_scale = old.scale or 0
        new_scale = new.scale or 0
        # Both the integer part and the decimal part must keep their room.
        return (new.precision - new_scale) >= (old.precision - old_scale) and new_scale >= old_scale

    return False


# ── Column defaults, used to fill existing rows ────────────────────────────────

_UNRESOLVED = object()


def _default_value(column: Any) -> Any:
    """
    The value existing rows should get for a newly added NOT NULL column.

    YAML `default:` becomes a Python-side SQLAlchemy default, which only fires
    on INSERT — rows already in the table need it applied explicitly.  A
    callable default (`datetime.now`, `$op_date`) is called once, so every
    existing row gets the same value: the moment of the sync, which is the
    honest answer when the real one was never recorded.
    """
    default = column.default
    if default is None:
        return _UNRESOLVED
    if getattr(default, 'is_callable', False):
        for args in ((None,), ()):
            try:
                return default.arg(*args)
            except TypeError:
                continue
        return _UNRESOLVED
    if getattr(default, 'is_scalar', False) or not hasattr(default, 'arg'):
        return getattr(default, 'arg', default)
    return _UNRESOLVED


def _quote(value: Any) -> str:
    """Render a value for a SQL hint (display only — never executed)."""
    if value is None:
        return 'NULL'
    if isinstance(value, bool):
        return '1' if value else '0'
    if isinstance(value, (int, float)):
        return str(value)
    return "'" + str(value).replace("'", "''") + "'"


# ── What the engine can do ─────────────────────────────────────────────────────

@dataclass(frozen=True)
class Capabilities:
    """
    The three things a sync needs to know about an engine. They are asked of
    the engine, not of its name, so that one more engine is one more row.

    ddl_transaction    'driver': the driver wraps DDL in the transaction;
                       'explicit': the engine can, but the driver does not open
                       one before DDL, so the sync opens it itself;
                       'none': every DDL statement commits on its own.
    constraints        'alter': foreign keys and unique constraints are added
                       and dropped in place; 'rebuild': only by rebuilding the
                       table; None: the sync does not know, and refuses.
    unique_nulls       True when several NULLs fit in a unique column.
    """
    ddl_transaction: str
    constraints: Optional[str]
    unique_nulls: bool


_CAPABILITIES: Dict[str, Capabilities] = {
    'sqlite': Capabilities('explicit', 'rebuild', True),
    'postgresql': Capabilities('driver', 'alter', True),
    'mysql': Capabilities('none', 'alter', True),
    'mariadb': Capabilities('none', 'alter', True),
    'mssql': Capabilities('driver', 'alter', False),
    'oracle': Capabilities('none', 'alter', True),
}

# An engine the sync has not met: nothing is assumed in its favour.
_UNKNOWN = Capabilities('none', None, False)


def capabilities(engine: Engine) -> Capabilities:
    return _CAPABILITIES.get(engine.dialect.name, _UNKNOWN)


# ── Classification ─────────────────────────────────────────────────────────────

def _table_row_count(conn: Any, table_name: str) -> int:
    return conn.execute(
        sa.select(sa.func.count()).select_from(sa.table(table_name))
    ).scalar_one()


def _classify_add_column(conn: Any, table_name: str, column: Any) -> Change:
    """
    A new column is safe unless it is NOT NULL and existing rows have no value
    to put in it.
    """
    target = f'{table_name}.{column.name}'
    type_str = str(column.type)

    if column.nullable:
        return Change(kind='add_column', verdict=SAFE, target=target,
                      description=f'new column {type_str}',
                      payload={'table': table_name, 'column': column})

    if column.server_default is not None:
        return Change(kind='add_column', verdict=SAFE, target=target,
                      description=f'new column {type_str} NOT NULL, server default',
                      payload={'table': table_name, 'column': column})

    value = _default_value(column)
    if value is not _UNRESOLVED:
        return Change(kind='add_column', verdict=SAFE, target=target,
                      description=f'new column {type_str} NOT NULL, '
                                  f'existing rows set to {value!r}',
                      payload={'table': table_name, 'column': column, 'backfill': value})

    if _table_row_count(conn, table_name) == 0:
        return Change(kind='add_column', verdict=SAFE, target=target,
                      description=f'new column {type_str} NOT NULL (table is empty)',
                      payload={'table': table_name, 'column': column})

    return Change(
        kind='add_column', verdict=REFUSED, target=target,
        description=f'new column {type_str} NOT NULL',
        reason='NOT NULL without a default, and the table has rows: '
               'existing rows have no value to receive',
        sql_hint=f'ALTER TABLE {table_name} ADD COLUMN {column.name} {type_str};\n'
                 f'UPDATE {table_name} SET {column.name} = <value>;',
    )


def _is_string_narrowing(old: Any, new: Any) -> bool:
    """A bounded string replacing a longer or unbounded one, Enum excluded."""
    old, new = _storage_type(old), _storage_type(new)
    if isinstance(old, sa.Enum) or isinstance(new, sa.Enum):
        return False
    return (isinstance(old, sa.String) and isinstance(new, sa.String)
            and new.length is not None
            and (old.length is None or old.length > new.length))


# The range each integer rank can hold, signed as every dialect stores them.
_INT_RANGE = {1: (-2**15, 2**15 - 1), 2: (-2**31, 2**31 - 1), 3: (-2**63, 2**63 - 1)}


def _is_int_narrowing(old: Any, new: Any) -> bool:
    old, new = _storage_type(old), _storage_type(new)
    return (isinstance(old, sa.Integer) and isinstance(new, sa.Integer)
            and _int_rank(new) < _int_rank(old))


def _classify_narrow_int(conn: Any, table_name: str, col_name: str, existing: Any,
                         old_type: Any, new_type: Any) -> Change:
    """
    A smaller integer is decided by the data, like a shorter string, with one
    difference: a value out of range has no forced answer. A truncated string
    is still part of what was there; a number clamped to the limit is a wrong
    number. So it is safe when everything fits, and manual otherwise.
    """
    target = f'{table_name}.{col_name}'
    low, high = _INT_RANGE[_int_rank(_storage_type(new_type))]
    col = sa.column(col_name)
    outside = _count(conn, table_name, sa.or_(col < low, col > high))
    if outside == 0:
        return Change(kind='narrow_int', verdict=SAFE, target=target,
                      description=f'type {old_type} -> {new_type}, every value fits',
                      payload={'table': table_name, 'column': col_name, 'old_type': old_type,
                               'new_type': new_type, 'existing': existing})
    return Change(
        kind='narrow_int', verdict=REFUSED, target=target,
        description=f'type {old_type} -> {new_type}',
        reason=f'{outside} value(s) outside {low}..{high}: '
               f'a clamped number would be a wrong one',
        sql_hint=f'ALTER TABLE {table_name} ALTER COLUMN {col_name} TYPE {new_type};',
    )


def _count(conn: Any, table_name: str, condition: Any) -> int:
    return conn.execute(
        sa.select(sa.func.count()).select_from(sa.table(table_name)).where(condition)
    ).scalar_one()


def _classify_narrow_string(conn: Any, table_name: str, col_name: str, existing: Any,
                            old_type: Any, new_type: Any) -> Change:
    """
    A shorter string is decided by the data, not by the types.

    If every stored value fits, nothing is lost and it is as safe as a
    widening. If some do not, forcing truncates them on purpose: Postgres
    would refuse the ALTER, SQLite would keep the long values under a length
    that no longer holds, and neither is the outcome anyone asked for.
    """
    target = f'{table_name}.{col_name}'
    length = _storage_type(new_type).length
    longer = _count(conn, table_name, sa.func.length(sa.column(col_name)) > length)
    payload = {'table': table_name, 'column': col_name, 'old_type': old_type,
               'new_type': new_type, 'existing': existing}
    if longer == 0:
        return Change(kind='narrow_string', verdict=SAFE, target=target,
                      description=f'type {old_type} -> {new_type}, every value fits',
                      payload=payload)
    return Change(
        kind='narrow_string', verdict=REFUSED, target=target,
        description=f'type {old_type} -> {new_type}',
        reason=f'{longer} value(s) longer than {length}: forcing truncates them',
        sql_hint=f'UPDATE {table_name} SET {col_name} = substr({col_name}, 1, {length}) '
                 f'WHERE length({col_name}) > {length};\n'
                 f'ALTER TABLE {table_name} ALTER COLUMN {col_name} TYPE {new_type};',
        forceable=True,
        payload={**payload, 'truncate': length},
    )


def _classify(conn: Any, diff: Any) -> Optional[Change]:
    """Turn one Alembic diff tuple into a Change, or None to drop it silently."""
    kind = diff[0]

    if kind == 'add_table':
        table = diff[1]
        return Change(kind='add_table', verdict=SAFE, target=table.name,
                      description=f'new table ({len(table.columns)} columns)',
                      payload={'table_obj': table})

    if kind == 'add_column':
        return _classify_add_column(conn, diff[2], diff[3])

    if kind == 'add_index':
        index = diff[1]
        return Change(kind='add_index', verdict=SAFE, target=index.table.name,
                      description=f'new index {index.name} '
                                  f'({", ".join(c.name for c in index.columns)})',
                      payload={'index': index})

    if kind == 'modify_type':
        _, _, table_name, col_name, existing, old_type, new_type = diff
        target = f'{table_name}.{col_name}'
        if _is_widening(old_type, new_type):
            return Change(kind='widen_type', verdict=SAFE, target=target,
                          description=f'type {old_type} -> {new_type}',
                          payload={'table': table_name, 'column': col_name,
                                   'old_type': old_type, 'new_type': new_type,
                                   'existing': existing})
        if _is_string_narrowing(old_type, new_type):
            return _classify_narrow_string(conn, table_name, col_name, existing,
                                           old_type, new_type)
        if _is_int_narrowing(old_type, new_type):
            return _classify_narrow_int(conn, table_name, col_name, existing,
                                        old_type, new_type)
        return Change(
            kind='modify_type', verdict=REFUSED, target=target,
            description=f'type {old_type} -> {new_type}',
            reason='not a widening: existing values may not fit the new type',
            sql_hint=f'ALTER TABLE {table_name} ALTER COLUMN {col_name} TYPE {new_type};',
        )

    if kind == 'modify_nullable':
        _, _, table_name, col_name, existing, old_null, new_null = diff
        target = f'{table_name}.{col_name}'
        if old_null is False and new_null is True:
            return Change(kind='relax_nullable', verdict=SAFE, target=target,
                          description='NOT NULL -> nullable',
                          payload={'table': table_name, 'column': col_name,
                                   'existing': existing, 'nullable': True})
        return Change(
            kind='modify_nullable', verdict=REFUSED, target=target,
            description='nullable -> NOT NULL',
            reason='existing rows may hold NULL',
            sql_hint=f'UPDATE {table_name} SET {col_name} = <value> '
                     f'WHERE {col_name} IS NULL;\n'
                     f'ALTER TABLE {table_name} ALTER COLUMN {col_name} SET NOT NULL;',
        )

    # Server defaults and comments are reflected too unevenly across dialects to
    # be worth chasing; they never affect what the application can store.
    if kind in ('modify_default', 'modify_comment', 'add_table_comment',
                'remove_table_comment'):
        return Change(kind=kind, verdict=IGNORED, target=str(diff[2] if len(diff) > 2 else diff[1]),
                      description='default/comment difference — not tracked')

    if kind == 'remove_column':
        _, _, table_name, column = diff
        filled = _count(conn, table_name, sa.column(column.name).isnot(None))
        return Change(
            kind='remove_column', verdict=REFUSED, target=f'{table_name}.{column.name}',
            description='column exists in the database but not in the schema',
            reason=f'dropping it loses {filled} non-empty value(s)',
            sql_hint=f'ALTER TABLE {table_name} DROP COLUMN {column.name};',
            forceable=True,
            payload={'table': table_name, 'column': column.name},
        )

    if kind == 'remove_index':
        index = diff[1]
        return Change(
            kind='remove_index', verdict=REFUSED, target=index.table.name,
            description=f'index {index.name} exists in the database but not in the schema',
            reason='an index may have been added on purpose outside the schema',
            sql_hint=f'DROP INDEX {index.name};',
            forceable=True,
            payload={'table': index.table.name, 'index': index.name},
        )

    # Anything a future Alembic reports: refuse by default.  An unknown
    # difference is exactly the case not to guess about.  Foreign keys and
    # unique constraints never get here: `_constraint_changes` takes them.
    target = ''
    for item in diff[1:]:
        table = getattr(item, 'table', None)
        name = getattr(table, 'name', None) or getattr(item, 'name', None)
        if isinstance(name, str):
            target = name
            break
    return Change(
        kind=kind, verdict=REFUSED, target=target or '?',
        description=f'{kind.replace("_", " ")}',
        reason='not applied automatically: db-sync does not know this kind of change',
    )


# ── Constraints: foreign keys and unique ──────────────────────────────────────
#
# The same bar as everything else, decided by the data: a constraint is added
# when every row already satisfies it, so nothing has to be chosen and nothing
# is lost.  Rows that break it (orphans, duplicates) need a person to say what
# they become, and stay manual.  A new column is all NULL, which breaks
# nothing, so its constraints come with it.  Dropping a constraint loses no
# data, but it may have been added outside the schema on purpose: forceable,
# like an index.

_CONSTRAINT_KINDS = ('add_fk', 'remove_fk', 'add_constraint', 'remove_constraint')


def _fk_spec(fk: Any) -> Dict[str, Any]:
    """What identifies a foreign key, read the same way from metadata and from
    a reflected table (whose referred table may not be resolvable)."""
    targets = [element.target_fullname.split('.') for element in fk.elements]
    return {
        'kind': 'fk',
        'table': fk.parent.name,
        'name': fk.name if isinstance(fk.name, str) else None,
        'columns': list(fk.column_keys),
        'referred': targets[0][-2],
        'remote': [target[-1] for target in targets],
        'ondelete': fk.ondelete,
        'onupdate': fk.onupdate,
    }


def _unique_spec(constraint: Any) -> Dict[str, Any]:
    return {
        'kind': 'unique',
        'table': constraint.table.name,
        'name': constraint.name if isinstance(constraint.name, str) else None,
        'columns': [column.name for column in constraint.columns],
    }


def _actions(spec: Dict[str, Any]) -> str:
    """The referential actions of a foreign key, as the DDL spells them."""
    return ' '.join(f'ON {option[2:].upper()} {spec[option]}'
                    for option in ('ondelete', 'onupdate') if spec.get(option))


def _describe(spec: Dict[str, Any]) -> str:
    if spec['kind'] == 'unique':
        return f'unique ({", ".join(spec["columns"])})'
    text = (f'foreign key ({", ".join(spec["columns"])}) -> '
            f'{spec["referred"]}({", ".join(spec["remote"])})')
    actions = _actions(spec)
    return f'{text} {actions}' if actions else text


def _spec_target(spec: Dict[str, Any]) -> str:
    return f'{spec["table"]}.{",".join(spec["columns"])}'


def _fk_signature(spec: Dict[str, Any]) -> Tuple[Any, ...]:
    """A foreign key without its options: two specs with the same signature and
    different options are the same key with a changed ON DELETE / ON UPDATE."""
    return (spec['table'], tuple(spec['columns']), spec['referred'], tuple(spec['remote']))


def _orphans(conn: Any, spec: Dict[str, Any], existing_tables: set) -> int:
    """Rows whose key points at nothing — the rows a new foreign key would reject."""
    table = sa.table(spec['table'], *[sa.column(c) for c in spec['columns']])
    filled = sa.and_(*[table.c[c].isnot(None) for c in spec['columns']])
    if spec['referred'] not in existing_tables:
        # A table created by this same sync is empty: every key is an orphan.
        return _count(conn, spec['table'], filled)
    referred = sa.table(spec['referred'], *[sa.column(c) for c in spec['remote']])
    match = sa.exists().where(sa.and_(*[
        referred.c[remote] == table.c[local]
        for local, remote in zip(spec['columns'], spec['remote'])]))
    return conn.execute(
        sa.select(sa.func.count()).select_from(table).where(filled, ~match)
    ).scalar_one()


def _duplicates(conn: Any, spec: Dict[str, Any], unique_nulls: bool) -> int:
    """Rows sharing a value with another row — the rows a unique constraint rejects."""
    table = sa.table(spec['table'], *[sa.column(c) for c in spec['columns']])
    columns = [table.c[c] for c in spec['columns']]
    grouped = sa.select(sa.func.count().label('n')).select_from(table)
    if unique_nulls:
        grouped = grouped.where(sa.and_(*[c.isnot(None) for c in columns]))
    grouped = grouped.group_by(*columns).having(sa.func.count() > 1).subquery()
    return conn.execute(sa.select(sa.func.coalesce(sa.func.sum(grouped.c.n), 0))).scalar_one()


def _orphans_hint(spec: Dict[str, Any]) -> str:
    local, remote = ', '.join(spec['columns']), ', '.join(spec['remote'])
    return (f'SELECT * FROM {spec["table"]} WHERE ({local}) NOT IN '
            f'(SELECT {remote} FROM {spec["referred"]});')


def _duplicates_hint(spec: Dict[str, Any]) -> str:
    columns = ', '.join(spec['columns'])
    return (f'SELECT {columns}, COUNT(*) FROM {spec["table"]} '
            f'GROUP BY {columns} HAVING COUNT(*) > 1;')


def _fold_into_column(conn: Any, caps: Capabilities, change: Change,
                      spec: Dict[str, Any], existing_tables: set) -> None:
    """
    A constraint on a column this sync adds travels with the column.

    The column arrives NULL in every row, which no foreign key and no unique
    constraint rejects.  Two exceptions, both decided by the rows: a backfilled
    value repeated over several rows breaks a unique constraint, and one that
    points at nothing breaks a foreign key; and an engine where NULLs collide
    in a unique column refuses as soon as two rows exist.
    """
    change.payload.setdefault('constraints', []).append(spec)
    change.description += f', {_describe(spec)}'
    if change.verdict != SAFE:
        return

    reason = ''
    if caps.constraints is None:
        reason = f'db-sync does not know how {conn.dialect.name} adds constraints'
    elif spec['kind'] == 'unique':
        repeated = 'backfill' in change.payload or not caps.unique_nulls
        if repeated and _table_row_count(conn, spec['table']) > 1:
            reason = ('every existing row would get the same value, '
                      'which the unique constraint rejects')
    elif 'backfill' in change.payload:
        value = change.payload['backfill']
        found = 0
        if spec['referred'] in existing_tables:
            found = _count(conn, spec['referred'], sa.column(spec['remote'][0]) == value)
        if not found:
            reason = (f'existing rows would get {value!r}, which is not in '
                      f'{spec["referred"]}.{spec["remote"][0]}')
    if reason:
        change.verdict = REFUSED
        change.reason = reason


def _constraint_changes(conn: Any, caps: Capabilities, items: List[Any],
                        added: Dict[str, Change]) -> List[Change]:
    """
    Turn the constraint items of a comparison into changes.  `added` maps
    'table.column' to the add_column change of a column this sync creates:
    a constraint entirely on new columns is folded into it instead.
    """
    existing_tables = set(sa.inspect(conn).get_table_names())
    adds: List[Dict[str, Any]] = []
    drops: List[Dict[str, Any]] = []
    for item in items:
        kind, obj = item[0], item[1]
        if kind in ('add_fk', 'remove_fk'):
            spec = _fk_spec(obj)
        elif isinstance(obj, sa.UniqueConstraint):
            spec = _unique_spec(obj)
        else:
            continue
        (adds if kind.startswith('add') else drops).append(spec)

    changes: List[Change] = []

    # A key whose only difference is ON DELETE / ON UPDATE arrives as a drop
    # and an add: one change, which touches no data.
    dropped_fks = {_fk_signature(s): s for s in drops if s['kind'] == 'fk'}
    for spec in [s for s in adds if s['kind'] == 'fk']:
        old = dropped_fks.pop(_fk_signature(spec), None)
        if old is None:
            continue
        adds.remove(spec)
        drops.remove(old)
        change = Change(
            kind='modify_fk', verdict=SAFE, target=_spec_target(spec),
            description=f'{_describe(spec)}, was {_actions(old) or "no action"}',
            payload={'table': spec['table'], 'constraints': [
                dict(old, op='drop'), dict(spec, op='add')]})
        if caps.constraints is None:
            change.verdict = REFUSED
            change.reason = f'db-sync does not know how {conn.dialect.name} changes constraints'
        changes.append(change)

    for spec in adds:
        spec = dict(spec, op='add')
        new = [added.get(f'{spec["table"]}.{c}') for c in spec['columns']]
        if all(new) and len({id(c) for c in new}) == 1:
            _fold_into_column(conn, caps, new[0], spec, existing_tables)
            continue
        kind = 'add_fk' if spec['kind'] == 'fk' else 'add_unique'
        change = Change(kind=kind, verdict=SAFE, target=_spec_target(spec),
                        description=_describe(spec),
                        payload={'table': spec['table'], 'constraints': [spec]})
        if caps.constraints is None:
            change.verdict = REFUSED
            change.reason = f'db-sync does not know how {conn.dialect.name} adds constraints'
        elif any(new):
            change.verdict = REFUSED
            change.reason = 'the constraint mixes new and existing columns'
        elif spec['kind'] == 'fk':
            orphans = _orphans(conn, spec, existing_tables)
            if orphans:
                change.verdict = REFUSED
                change.reason = (f'{orphans} row(s) point at nothing in {spec["referred"]}: '
                                 'set them to NULL or to a valid key, or delete them')
                change.sql_hint = _orphans_hint(spec)
        else:
            duplicates = _duplicates(conn, spec, caps.unique_nulls)
            if duplicates:
                change.verdict = REFUSED
                change.reason = (f'{duplicates} row(s) share a value with another row: '
                                 'decide which value each one keeps')
                change.sql_hint = _duplicates_hint(spec)
        changes.append(change)

    for spec in drops:
        spec = dict(spec, op='drop')
        kind = 'remove_fk' if spec['kind'] == 'fk' else 'remove_unique'
        forceable = caps.constraints is not None
        changes.append(Change(
            kind=kind, verdict=REFUSED, target=_spec_target(spec),
            description=f'{_describe(spec)} exists in the database but not in the schema',
            reason=('dropping it loses no data, but it may have been added on purpose '
                    'outside the schema' if forceable else
                    f'db-sync does not know how {conn.dialect.name} drops constraints'),
            forceable=forceable,
            payload={'table': spec['table'], 'constraints': [spec]},
        ))

    return changes


# ── Public API ─────────────────────────────────────────────────────────────────

def _primary_key_changes(engine: Engine, metadata: sa.MetaData) -> List[Change]:
    """
    Report a table whose key in the database is not the key in the schema.

    The comparison engine does not look at constraints, so a changed key is
    invisible to it — it only sees the shadow it casts, a column appearing and
    an index appearing. Where that shadow is applicable (an empty table, a
    column with a default) a sync would add the column and stop, leaving a
    database that reports itself aligned while the key is somewhere else: the
    silent divergence this whole module exists to prevent.

    Nothing here is ever applied. Changing a key means rebuilding the table —
    new shape, copy the rows, swap — which is a data transformation, and the
    closed list stops before those on purpose.
    """
    changes: List[Change] = []
    inspector = sa.inspect(engine)
    existing = set(inspector.get_table_names())

    for table in metadata.tables.values():
        if table.name not in existing:
            continue
        in_db = tuple(inspector.get_pk_constraint(table.name).get('constrained_columns') or ())
        in_schema = tuple(col.name for col in table.primary_key.columns)
        if in_db == in_schema:
            continue
        changes.append(Change(
            kind='modify_primary_key', verdict=REFUSED, target=table.name,
            description=f'primary key ({", ".join(in_db) or "none"}) '
                        f'-> ({", ".join(in_schema) or "none"})',
            reason='a key change rebuilds the table: the comparison engine cannot see it, '
                   'and no sync applies it',
            sql_hint=f'CREATE TABLE {table.name}__new (…);\n'
                     f'INSERT INTO {table.name}__new SELECT … FROM {table.name};\n'
                     f'DROP TABLE {table.name};\n'
                     f'ALTER TABLE {table.name}__new RENAME TO {table.name};',
        ))
    return changes


def diff_schema(engine: Engine, metadata: sa.MetaData) -> SchemaDiff:
    """
    Compare the database behind `engine` with `metadata`.

    Tables the schema does not declare are not looked at at all: they may
    belong to a host application, to another tenant, or to a plugin that is not
    loaded, and nothing distinguishes those from a table someone meant to
    remove — so a whole table missing from the schema is silence, by design.
    Inside a declared table the question is different: the table is ours, so a
    column the schema no longer declares is a real difference and gets
    reported (never applied).
    """
    compare_metadata, MigrationContext, _ = _alembic()

    known = {t.name for t in metadata.tables.values()}

    def include_object(obj, name, type_, reflected, compare_to):
        return name in known if type_ == 'table' else True

    changes: List[Change] = []
    with engine.connect() as conn:
        context = MigrationContext.configure(
            conn,
            opts={'compare_type': True, 'include_object': include_object},
        )
        constraints: List[Any] = []
        for raw in compare_metadata(context, metadata):
            # Column-level differences arrive grouped in a list.
            for item in (raw if isinstance(raw, list) else [raw]):
                if item[0] in _CONSTRAINT_KINDS:
                    constraints.append(item)
                    continue
                change = _classify(conn, item)
                if change is not None:
                    changes.append(change)
        added = {c.target: c for c in changes if c.kind == 'add_column'}
        changes.extend(_constraint_changes(conn, capabilities(engine), constraints, added))

    changes.extend(_primary_key_changes(engine, metadata))
    return SchemaDiff(changes=_ordered(changes))


def _ordered(changes: List[Change]) -> List[Change]:
    """Report them in the order a sync carries them out (see `_run`)."""
    rank = {'add_table': 0, 'add_column': 1, 'widen_type': 2, 'narrow_string': 2,
            'narrow_int': 2,
            'relax_nullable': 2, 'modify_fk': 3, 'add_fk': 3, 'add_unique': 3,
            'add_index': 3}
    return sorted(changes, key=lambda c: rank.get(c.kind, 4))


def format_diff(diff: SchemaDiff, sync_command: Optional[str] = 'db-sync') -> str:
    """
    Render the comparison for a terminal.  `sync_command` names the command
    that would apply it; pass None when the caller is that command.
    """
    if diff.is_aligned:
        return 'Database aligned with the schema.'

    lines: List[str] = []

    if diff.safe:
        lines.append(f'Applicable automatically ({len(diff.safe)}):')
        for change in diff.safe:
            lines.append(f'  + {change.target:<40} {change.description}')

    if diff.refused:
        if lines:
            lines.append('')
        lines.append(f'Needs a decision ({len(diff.refused)}) — not applied:')
        for change in diff.refused:
            mark = '  (--force)' if change.forceable else ''
            lines.append(f'  ! {change.target:<40} {change.description}{mark}')
            lines.append(f'      {change.reason}')
            for statement in change.sql_hint.splitlines():
                lines.append(f'      {statement}')

    if diff.safe and sync_command:
        lines.append('')
        lines.append(f'Run `{sync_command}` to apply the {len(diff.safe)} change(s) above.')
    if diff.forceable and sync_command:
        lines.append(f'`{sync_command} --force` also applies the {len(diff.forceable)} '
                     f'marked --force, losing the data they name: take a backup first.')

    return '\n'.join(lines)


def _batch_needed(engine: Engine) -> bool:
    """SQLite has no ALTER COLUMN: altering one means rebuilding the table."""
    return engine.dialect.name == 'sqlite'


def _copy_of(column: Any, *, nullable: Optional[bool] = None) -> Any:
    """
    A detached copy of a metadata column, so the live metadata is not touched.
    Bare of constraints: its foreign keys and unique constraint are changes of
    their own (`_constraint_changes`), applied in the constraint phase, and so
    is the index of `index=True`, applied in the index phase.
    """
    copy = column._copy() if hasattr(column, '_copy') else column.copy()
    copy.unique = False
    copy.index = None
    for fk in list(copy.foreign_keys):
        copy.foreign_keys.discard(fk)
    if nullable is not None:
        copy.nullable = nullable
    return copy


class _Shape:
    """
    The tables as a rebuild will find them, while rendering offline.

    Online, a rebuild reflects the table itself and sees whatever the earlier
    steps did to it.  Offline nothing is executed, so the same knowledge has to
    be carried by hand: the table is reflected once and then kept up to date
    with every step rendered, or a plan touching one table twice would describe
    the second step against a table that no longer exists in that form.
    """

    def __init__(self, conn: Any) -> None:
        self.conn = conn
        self.tables: Dict[str, sa.Table] = {}

    def of(self, table: str) -> sa.Table:
        if table not in self.tables:
            self.tables[table] = sa.Table(table, sa.MetaData(), autoload_with=self.conn)
        return self.tables[table]

    def column_added(self, table: str, column: Any) -> None:
        self.of(table).append_column(column)

    def column_dropped(self, table: str, column: str) -> None:
        self.of(table)._columns.remove(self.of(table).c[column])

    def column_altered(self, table: str, column: str, type_: Any,
                       nullable: Optional[bool]) -> None:
        target = self.of(table).c[column]
        if type_ is not None:
            target.type = type_
        if nullable is not None:
            target.nullable = nullable


def _literal(statement: Any, engine: Engine) -> Any:
    """
    Render bound values inline, for the plan only: a dry run showing
    `SET copies=?` would hide the very thing there is to review.  What actually
    runs keeps its parameters bound, where the driver handles the typing.
    """
    try:
        return str(statement.compile(dialect=engine.dialect,
                                     compile_kwargs={'literal_binds': True}))
    except Exception:
        return statement


def _run(op: Any, conn: Any, engine: Engine, changes: List[Change],
         reflect: bool) -> None:
    """
    Emit the operations for `changes` through the Alembic operations object.

    Everything goes through `op`, never through the connection directly: that
    is what lets the very same code render the plan without executing it.  In
    offline mode `op.get_bind()` is a buffer wearing the shape of a connection,
    so a statement sent to it is written down instead of run.

    `reflect` is False when rendering offline, where a rebuild cannot look at
    the database and is handed the table to copy instead.

    The phases are what keep a table from being rebuilt more than once: new
    columns and their backfills first, then every alteration that table needs
    in a single pass, then the indexes — which may sit on a column added a
    moment ago.
    """
    shape = None if reflect else _Shape(conn)
    alterations: Dict[str, List[Dict[str, Any]]] = {}
    constraints: Dict[str, List[Dict[str, Any]]] = {}
    indexes: List[Any] = []

    def alter(table: str, **kwargs: Any) -> None:
        alterations.setdefault(table, []).append(kwargs)

    for change in changes:
        kind = change.kind
        payload = change.payload
        for spec in payload.get('constraints', ()):
            constraints.setdefault(spec['table'], []).append(spec)

        if kind == 'add_table':
            payload['table_obj'].create(op.get_bind(), checkfirst=False)

        elif kind == 'add_column':
            table, column = payload['table'], payload['column']
            if 'backfill' in payload:
                # Three steps, because a Python-side default never reaches rows
                # that already exist: widen the door, fill, then lock.  The
                # locking is left to the alteration phase, where it costs the
                # same rebuild as everything else this table needs.
                op.add_column(table, _copy_of(column, nullable=True))
                target = sa.table(table, sa.column(column.name, column.type))
                update = target.update().values(**{column.name: payload['backfill']})
                op.execute(_literal(update, engine) if shape else update)
                if shape:
                    shape.column_added(table, _copy_of(column, nullable=True))
                alter(table, column=column.name, existing_type=column.type,
                      nullable=False)
            else:
                op.add_column(table, _copy_of(column))
                if shape:
                    shape.column_added(table, _copy_of(column))

        elif kind in ('widen_type', 'narrow_string', 'narrow_int'):
            if 'truncate' in payload:
                # Explicit, before the alteration: the same outcome on every
                # dialect, where the ALTER alone would fail or keep the excess.
                table, column, length = payload['table'], payload['column'], payload['truncate']
                col = sa.column(column)
                update = (sa.table(table, col).update()
                          .where(sa.func.length(col) > length)
                          .values(**{column: sa.func.substr(col, 1, length)}))
                op.execute(_literal(update, engine) if shape else update)
            alter(payload['table'], column=payload['column'],
                  existing_type=payload['old_type'], type_=payload['new_type'],
                  nullable=payload['existing'].get('existing_nullable'))

        elif kind == 'remove_column':
            alter(payload['table'], column=payload['column'], drop=True)

        elif kind == 'remove_index':
            # First, so that a rebuild of the same table does not bring it back.
            op.drop_index(payload['index'], table_name=payload['table'])

        elif kind == 'relax_nullable':
            alter(payload['table'], column=payload['column'], nullable=True)

        elif kind == 'add_index':
            indexes.append(payload['index'])

    if capabilities(engine).constraints == 'rebuild':
        # Columns and constraints of a table, all in its one rebuild.
        for table in dict.fromkeys([*alterations, *constraints]):
            _alter_table(op, shape, engine, table, alterations.get(table, []),
                         constraints.get(table, []))
    else:
        # Drops first, so that dropping a column finds no constraint on it;
        # adds after the alterations, on columns already in their final type.
        for table, specs in constraints.items():
            for spec in specs:
                if spec['op'] == 'drop':
                    op.drop_constraint(spec['name'], table,
                                       type_='foreignkey' if spec['kind'] == 'fk' else 'unique')
        for table, columns in alterations.items():
            _alter_table(op, shape, engine, table, columns)
        for table, specs in constraints.items():
            for spec in specs:
                if spec['op'] != 'add':
                    continue
                if spec['kind'] == 'fk':
                    op.create_foreign_key(None, table, spec['referred'], spec['columns'],
                                          spec['remote'], ondelete=spec['ondelete'],
                                          onupdate=spec['onupdate'])
                else:
                    op.create_unique_constraint(None, table, spec['columns'])

    # Last: a rebuild only restores the indexes the table had when it was
    # copied, so one created earlier in the run would go down with it.
    for index in indexes:
        op.create_index(index.name, index.table.name,
                        [c.name for c in index.columns], unique=index.unique)


def _reshaped(source: sa.Table, specs: List[Dict[str, Any]]) -> sa.Table:
    """
    `source` with the constraint changes of `specs` applied: the table a
    rebuild creates.  The tables its foreign keys point at stand in as stubs,
    since rendering a REFERENCES clause needs only their name and columns.
    """
    metadata = sa.MetaData()
    table = source.to_metadata(metadata)

    for spec in specs:
        if spec['op'] != 'drop':
            continue
        for constraint in list(table.constraints):
            if spec['kind'] == 'fk' and isinstance(constraint, sa.ForeignKeyConstraint):
                if _fk_signature(_fk_spec(constraint)) != _fk_signature(spec):
                    continue
                for element in constraint.elements:
                    element.parent.foreign_keys.discard(element)
                table.foreign_keys.discard(constraint.elements[0])
            elif spec['kind'] == 'unique' and isinstance(constraint, sa.UniqueConstraint):
                if {c.name for c in constraint.columns} != set(spec['columns']):
                    continue
            else:
                continue
            table.constraints.discard(constraint)

    for spec in specs:
        if spec['op'] != 'add':
            continue
        if spec['kind'] == 'fk':
            table.append_constraint(sa.ForeignKeyConstraint(
                spec['columns'], [f'{spec["referred"]}.{r}' for r in spec['remote']],
                ondelete=spec['ondelete'], onupdate=spec['onupdate']))
        else:
            table.append_constraint(sa.UniqueConstraint(*spec['columns']))

    for fk in table.foreign_keys:
        referred, column = fk.target_fullname.split('.')[-2:]
        stub = metadata.tables.get(referred)
        if stub is None:
            stub = sa.Table(referred, metadata)
        if column not in stub.c:
            stub.append_column(sa.Column(column, fk.parent.type))
    return table


def _alter_table(op: Any, shape: Optional['_Shape'], engine: Engine, table: str,
                 columns: List[Dict[str, Any]],
                 constraints: Optional[List[Dict[str, Any]]] = None) -> None:
    """
    Alter every column of one table in a single pass.

    Where the dialect can alter a column in place that is just a loop; on
    SQLite it is one table rebuild instead of one per column, which on a large
    table is the difference that matters.  The constraint changes of the table
    ride the same rebuild: SQLite has no other way to add or drop them.
    """
    if not _batch_needed(engine):
        for spec in columns:
            if spec.get('drop'):
                op.drop_column(table, spec['column'])
            else:
                op.alter_column(table, spec.pop('column'), **spec)
        return

    # Rebuilding copies the table as it stands, so columns the schema does not
    # know about — and the data in them — come across untouched.
    batch_kwargs: Dict[str, Any] = {}
    if constraints:
        source = (shape.of(table) if shape is not None
                  else sa.Table(table, sa.MetaData(), autoload_with=op.get_bind()))
        batch_kwargs['copy_from'] = _reshaped(source, constraints)
        batch_kwargs['recreate'] = 'always'
    elif shape is not None:
        batch_kwargs['copy_from'] = shape.of(table)
    with op.batch_alter_table(table, **batch_kwargs) as batch:
        for spec in columns:
            if spec.get('drop'):
                batch.drop_column(spec['column'])
            else:
                batch.alter_column(spec['column'],
                                   **{k: v for k, v in spec.items() if k != 'column'})
    if shape is not None:
        if constraints:
            shape.tables[table] = batch_kwargs['copy_from']
        for spec in columns:
            if spec.get('drop'):
                shape.column_dropped(table, spec['column'])
            else:
                shape.column_altered(table, spec['column'],
                                     spec.get('type_'), spec.get('nullable'))


def _to_apply(diff: SchemaDiff, force: bool) -> List[Change]:
    """The safe changes, plus the forceable ones when forcing, in run order."""
    return _ordered(diff.safe + (diff.forceable if force else []))


def plan_sql(engine: Engine, diff: SchemaDiff, force: bool = False) -> str:
    """
    The DDL a sync would run, rendered without touching the database.

    Alembic's offline mode writes the statements to a buffer instead of the
    connection; nothing is executed, and the connection is only used to reflect
    the tables a rebuild copies from.
    """
    import io

    _, MigrationContext, Operations = _alembic()

    changes = _to_apply(diff, force)
    if not changes:
        return ''

    buffer = io.StringIO()
    with engine.connect() as conn:
        context = MigrationContext.configure(
            conn, opts={'as_sql': True, 'output_buffer': buffer})
        op = Operations(context)
        _run(op, conn, engine, changes, reflect=False)
    return buffer.getvalue()


@contextmanager
def _ddl_transaction(engine: Engine, caps: Capabilities,
                     violations: Optional[List[str]] = None) -> Iterator[Any]:
    """
    A connection whose statements all succeed or all roll back, where the
    engine allows it.  The SQLite driver opens a transaction only before data
    statements, so DDL would commit one statement at a time and a failure
    halfway would leave the table half changed: the transaction is opened by
    hand, on a connection the driver leaves alone.

    On SQLite the foreign keys are off while the DDL runs, as SQLite asks for
    a table rebuild: dropping the old copy of a table is a DELETE of its rows,
    which with the keys on would cascade to the rows that point at it. Before
    the commit `foreign_key_check` lists the rows left pointing at nothing,
    into `violations`.
    """
    if caps.ddl_transaction != 'explicit':
        with engine.begin() as conn:
            yield conn
        return
    with engine.connect() as conn:
        conn = conn.execution_options(isolation_level='AUTOCOMMIT')
        # Only outside a transaction: inside one, SQLite ignores the pragma.
        enforced = conn.exec_driver_sql('PRAGMA foreign_keys').scalar()
        conn.exec_driver_sql('PRAGMA foreign_keys=OFF')
        try:
            conn.exec_driver_sql('BEGIN')
            try:
                yield conn
                if violations is not None:
                    violations.extend(_dangling(conn))
            except BaseException:
                conn.exec_driver_sql('ROLLBACK')
                raise
            conn.exec_driver_sql('COMMIT')
        finally:
            if enforced:
                conn.exec_driver_sql('PRAGMA foreign_keys=ON')


def _dangling(conn: Any) -> List[str]:
    """The rows pointing at nothing, counted by table and target: `books -> authors: 3`."""
    counts: Dict[Tuple[str, str], int] = {}
    for table, _rowid, parent, _fk in conn.exec_driver_sql('PRAGMA foreign_key_check'):
        counts[(table, parent)] = counts.get((table, parent), 0) + 1
    return [f'{table} -> {parent}: {n}' for (table, parent), n in sorted(counts.items())]


def apply_diff(engine: Engine, diff: SchemaDiff,
               logger: Optional[logging.Logger] = None,
               force: bool = False) -> List[str]:
    """
    Run the safe subset of `diff`, plus the forceable one with `force`.
    Returns the SQL statements executed.

    Other refused changes are not touched — they are not even represented here
    as operations.  What ran is logged, since a state-based sync keeps no
    history of its own.
    """
    _, MigrationContext, Operations = _alembic()

    changes = _to_apply(diff, force)
    if not changes:
        return []

    executed: List[str] = []

    @sa.event.listens_for(engine, 'before_cursor_execute')
    def _capture(conn, cursor, statement, parameters, context, executemany):
        executed.append(' '.join(statement.split()))

    caps = capabilities(engine)
    if caps.ddl_transaction == 'none' and logger:
        logger.warning('schema sync: %s commits every DDL statement on its own, '
                       'a failure leaves the earlier ones applied', engine.dialect.name)
    dangling: List[str] = []
    try:
        with _ddl_transaction(engine, caps, dangling) as conn:
            context = MigrationContext.configure(conn)
            op = Operations(context)
            _run(op, conn, engine, changes, reflect=True)
    finally:
        sa.event.remove(engine, 'before_cursor_execute', _capture)

    ddl = [s for s in executed
           if s.upper().startswith(('CREATE', 'ALTER', 'DROP', 'UPDATE', 'INSERT INTO'))]
    if logger:
        for change in changes:
            logger.info('schema sync: %s — %s', change.target, change.description)
        for statement in ddl:
            logger.info('schema sync SQL: %s', statement)
    if dangling:
        # Rows the database accepted while it did not check: an update of one
        # of them will be refused until its reference is mended.
        (logger or logging.getLogger(__name__)).warning(
            'schema sync: rows pointing at a row that does not exist (%s)', '; '.join(dangling))
    return ddl


def check_on_startup(engine: Engine, metadata: sa.MetaData, policy: str,
                     logger: Optional[logging.Logger] = None,
                     sync_command: str = 'db-sync') -> Optional[SchemaDiff]:
    """
    Compare at boot and act according to `policy`: 'error' (default) stops the
    server, 'warn' logs, 'off' skips the comparison altogether.

    Failing at startup is the cheap outcome: the expensive one is an
    application serving requests against a database it no longer matches.
    """
    if policy in (None, '', 'off', False):
        return None
    if policy not in ('error', 'warn'):
        raise ValueError(
            f"Unknown migrations.on_startup policy: {policy!r} (error | warn | off)")

    diff = diff_schema(engine, metadata)
    if diff.is_aligned:
        return diff

    report = format_diff(diff, sync_command=sync_command)
    if policy == 'error':
        raise SchemaOutOfDateError(
            'Database does not match the schema described by the plugins.\n\n'
            + report)
    (logger or logging.getLogger(__name__)).warning(
        'Database does not match the schema described by the plugins.\n%s', report)
    return diff
