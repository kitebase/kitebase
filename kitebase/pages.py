"""Page descriptors, and the tree a page declares.

Two things live here, and the second is the reason the first left the endpoint
module: resolving a page by id, and walking the resolved descriptor for the
collection nodes it carries.

**The seam.** A save arrives with a page id and never with a tree of tables: the
server loads its *own* descriptor to learn which collections exist, in which
table, and through which foreign key. If the tree came in the payload, the client
would be naming the tables to write, and anyone could name any of them.

The walk has two consumers — `get_page`, which fills `view.source.model` from the
node that declares it, and the tree endpoints, which validate every operation
against the map it returns. One function, so the two cannot diverge: what the
client renders and what the server accepts come from the same reading of the same
descriptor.
"""
import copy
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from kitebase import access
from kitebase.endpoints import prepare_parameters
from kitebase.errors import Invalid, NotFound
from kitebase.i18n import _, _f
from kitebase.querybuilder import DynamicQueryBuilder
import kitebase.presets
import kitebase.refsets
import kitebase.suggest
import kitebase.utils
from kitebase.utils import deep_merge

_JSON_SCALARS = (str, int, float, bool, type(None))

COLLECTION = 'collection'
BUTTON = 'button'


def strip_meta(obj: Any) -> Any:
    """Remove $plugin metadata keys and non-JSON-serializable objects.

    For a consumer that reads the whole descriptor, like the CLI dump. What goes
    to the client passes from `kitebase.outbound.to_client` instead, which also
    translates the labels and drops what is written for whoever develops.
    """
    if isinstance(obj, dict):
        return {k: strip_meta(v) for k, v in obj.items() if k != '$plugin'}
    if isinstance(obj, list):
        return [strip_meta(item) for item in obj]
    if isinstance(obj, _JSON_SCALARS):
        return obj
    # Drop anything else (DbTable, DbColumn, etc.) that can't be JSON-serialized
    return None


# ── Collection nodes ────────────────────────────────────────────────────────

@dataclass
class Collection:
    """A collection node: a child table and the column that ties it to its parent.

    `fk` is not a filter that gets read, it is a value the framework writes, so
    it is always declared — never deduced. `defaults` are stamped on rows created
    here, which is the other half of `domain`: what you filter for, you stamp at
    creation, or the row vanishes from the view that made it.
    """
    id: str
    model: str
    fk: str
    form: str
    domain: Any = None
    defaults: Dict[str, Any] = field(default_factory=dict)
    order_by: Optional[List[Any]] = None
    # The column that keeps the order the reader gave the rows: declared on the
    # node, it is the order they load in and the client renumbers it 1, 2, 3
    sequence: Optional[str] = None
    collections: Dict[str, 'Collection'] = field(default_factory=dict)


@dataclass
class Aggregate:
    """What a page allows to be written: a root table and its collection tree."""
    page: str
    model: str
    collections: Dict[str, Collection] = field(default_factory=dict)


def _where(node: Dict[str, Any], page_id: str) -> str:
    """Locate a bad node for an error message, naming the plugin when known."""
    plugin = node.get('$plugin')
    return f"page '{page_id}'" + (f" (plugin '{plugin}')" if plugin else '')


def _collect_nodes(obj: Any, found: List[Dict[str, Any]]) -> None:
    """Gather collection nodes from a content descriptor, at any nesting depth.

    A node may sit anywhere the layout allows — directly, or inside a `section`,
    `row`, `col` or `tabs`. Its own `view:` is not descended into: a collection
    nested under a collection is declared in the *row form*, not in the grid that
    presents it.
    """
    if isinstance(obj, list):
        for item in obj:
            _collect_nodes(item, found)
        return
    if not isinstance(obj, dict):
        return
    if obj.get('type') == COLLECTION:
        found.append(obj)
        return
    for value in obj.values():
        _collect_nodes(value, found)


def _face_pages(obj: Any, found: List[str]) -> None:
    """Gather the pages a button opens as another face of the *same* record.

    A button either opens something of this record or calls an endpoint
    (relations.md §19.1). When what it opens is a form named by id, that form may
    declare collections of its own — and they belong to this record, at this level,
    not one step down. The walk stops inside a collection node for the same reason
    `_collect_nodes` does: what hangs under a collection is the row form's business.
    """
    if isinstance(obj, list):
        for item in obj:
            _face_pages(item, found)
        return
    if not isinstance(obj, dict):
        return
    if obj.get('type') == COLLECTION:
        return
    if obj.get('type') == BUTTON:
        opens = obj.get('opens')
        if isinstance(opens, dict) and opens.get('type') == 'form' and opens.get('page'):
            found.append(opens['page'])
        return
    for value in obj.values():
        _face_pages(value, found)


def resolve_collections(page: Dict[str, Any], page_id: str) -> Dict[str, Collection]:
    """Validate the collection nodes of a resolved page, and complete them in place.

    `view.source.model` is filled from the node's `model:`, because the table is a
    fact of *persistence* and belongs where writing is decided — not deduced from
    a descriptor of *presentation*, which may be a `$ref` to a shared view or be
    replaced tomorrow. A view that declares a different model is an error naming
    both, never a silent merge.

    Runs after `resolve_refs` (so a view pulled in by `$ref` gets the value on its
    own expanded copy) and before metadata is stripped (so an error can still name
    the plugin).
    """
    nodes: List[Dict[str, Any]] = []
    _collect_nodes(page.get('content'), nodes)

    result: Dict[str, Collection] = {}
    for node in nodes:
        where = _where(node, page_id)

        cid = node.get('id')
        if not cid:
            raise ValueError(f"A collection node in {where} has no 'id'")
        if cid in result:
            raise ValueError(f"Duplicate collection id '{cid}' in {where}")

        model = node.get('model')
        if not model:
            raise ValueError(f"Collection '{cid}' in {where} declares no 'model'")

        fk = node.get('fk')
        if not fk:
            raise ValueError(
                f"Collection '{cid}' in {where} declares no 'fk' — the column that "
                f"points at the parent is written by the framework, so it is never deduced")

        view = node.get('view')
        order_by = None
        if isinstance(view, dict):
            source = view.setdefault('source', {})
            declared = source.get('model')
            if declared and declared != model:
                raise ValueError(
                    f"Collection '{cid}' in {where} writes to '{model}' but its view "
                    f"reads '{declared}'")
            source['model'] = model
            order_by = source.get('order_by')

        result[cid] = Collection(
            id=cid,
            model=model,
            fk=fk,
            # Lowercased, because that is how the convention is spelled on the
            # other side (a list asks for `{model}_form` in lower case) and a
            # declared page is looked up by exact id: spelling it two ways means
            # a declared `partner_form` is found from a list and missed from a
            # collection, which falls back to the auto-form without a word.
            form=node.get('form') or f'{model.lower()}_form',
            domain=node.get('domain'),
            defaults=node.get('defaults') or {},
            order_by=order_by,
            sequence=node.get('sequence'),
        )

    return result


# ── Auto-generated pages ────────────────────────────────────────────────────

def auto_list_page(table_name: str, table: Any, media: Any = None) -> Dict[str, Any]:
    """
    Auto-generate a minimal list page descriptor for a table.

    Convention: requested as '{table_name}_list' (e.g. 'author_list').
    Includes all non-secret effective_columns as table columns, save a Files
    column: its files are in a folder, not in the row, and a list of a hundred
    records does not read a hundred folders. A `hidden` column (a sequence)
    is the framework's business, not the reader's, and is left out too.
    FK columns are shown as raw id fields (no join auto-resolve).
    An image column shows the variant `media.list_variant` names, when it
    names one.

    A junction table needs no special case: it carries a key of its own like
    every other table, so its rows are addressable and add/delete mean something.
    """
    columns = []
    for col in table.effective_columns:
        if (col.attributes.get('secret') or col.attributes.get('hidden')
                or col.attributes.get('media') == 'files'):
            continue
        entry: Dict[str, Any] = {'field': col.name}
        label = col.attributes.get('label')
        if label:
            entry['title'] = label
        if col.attributes.get('media') == 'image' and getattr(media, 'list_variant', None):
            entry['variant'] = media.list_variant
        columns.append(entry)

    return {
        'title': table_name,
        '_auto': True,
        'content': {
            'type': 'table',
            'source': {'model': table_name},
            'columns': columns,
            'navigator': True,
        },
    }


def field_from_column(col: Any) -> Dict[str, Any]:
    """A form field as the column describes it: what a form knows before it says anything.

    Every attribute passes through, so the client applies what it knows (label,
    type, widget, foreign key...); only the DbTable object inside `foreign_key`
    is replaced by its name. The generated form is a list of these, and a
    written form gets them underneath what it declares.
    """
    attrs = col.attributes
    entry: Dict[str, Any] = {'name': col.name}
    for k, v in attrs.items():
        if k == 'foreign_key':
            fk_table = v.get('table')
            if fk_table:
                entry[k] = {'target': fk_table.name, 'field': v.get('id', 'id')}
            else:
                entry[k] = {fk_k: fk_v for fk_k, fk_v in v.items() if fk_k != 'table'}
        elif isinstance(v, _JSON_SCALARS) or isinstance(v, (list, dict)):
            entry[k] = v

    # Derived client hints not present in raw attributes. A key the database
    # assigns is never typed; one that is typed is required, and the form
    # locks it once the record exists.
    if attrs.get('primary_key'):
        if attrs.get('autoincrement'):
            entry['readonly'] = True
        else:
            entry['required'] = True
    if attrs.get('nullable') is False and attrs.get('default') is None:
        entry['required'] = True
    # Where the suggestions of a free-text column come from, resolved (suggest.py)
    if 'suggest' in attrs:
        spec = kitebase.suggest.client_spec(col, getattr(col.db, 'tables', None) or {})
        if spec is None:
            entry.pop('suggest', None)
        else:
            entry['suggest'] = spec
    return entry


def auto_form_page(table_name: str, table: Any, app: Any = None) -> Dict[str, Any]:
    """
    Auto-generate a form page descriptor for a table.

    Convention: '{table_name}_form' (e.g. 'book_form').
    PK columns are included: read-only when the database assigns them, typed
    on insert otherwise. Secret, hidden and virtual columns
    are skipped, save a Files column: it has no value in the row, but a widget
    that lists its folder.
    All column attributes are forwarded to the client (which applies what it knows).
    The only exception is foreign_key['table'] which is a non-serializable DbTable object.

    Collections are not derived here: an auto-form comes from the columns, and a
    collection is not a column. Deducing one would mean asking which tables hold a
    FK to this one — and `Book` would pull in `BookAuthor`, `Loan` and `Review`
    with equal right, while only the first belongs inside the book.
    """
    fields = [field_from_column(col) for col in table.effective_columns
              if not col.attributes.get('secret') and not col.attributes.get('hidden')
              and (not col.attributes.get('virtual') or col.attributes.get('media') == 'files')]
    # A junction the table reads as a field is edited where its columns are
    fields += [kitebase.refsets.field(app, ref) for ref in table.ref_sets.values()]

    return {
        'title': table_name,
        '_auto': True,
        'content': {
            'type': 'form',
            'source': {'model': table_name},
            'fields': fields,
            'policy': {'editable': True},
            'actions': {'toolbar': ['save', 'cancel']},
        },
    }


# The ids that always mean the generated page, whatever the plugins declare:
# `auto.partner_list` is the list built from the columns even where an
# application draws its own `partner_list`, and its rows open
# `auto.partner_form`. Every column of the model, no command: the way to a
# table for maintenance, where the database answers only to its constraints.
AUTO_PREFIX = 'auto.'


def resolve_auto_page(app: Any, page_id: str) -> Optional[Dict[str, Any]]:
    """
    Try to auto-generate a page from a conventional id.

    Supported patterns:
      {table_name}_list  →  auto list view for that table
      {table_name}_form  →  auto form descriptor for that table

    With AUTO_PREFIX in front the same pages, and the list opens its rows in
    the generated form rather than in `{table_name}_form`.

    Table name matching is case-insensitive (e.g. 'author_list' → 'Author').
    Returns None if no matching table is found.
    """
    if page_id.startswith(AUTO_PREFIX):
        page = resolve_auto_page(app, page_id[len(AUTO_PREFIX):])
        if page is not None and page['content']['type'] == 'table':
            model = page['content']['source']['model']
            page['content']['navigator'] = {'form_id': f'{AUTO_PREFIX}{model.lower()}_form'}
        return page
    for suffix in ('_list', '_form'):
        if page_id.endswith(suffix):
            base = page_id[:-len(suffix)]
            for t_name, t_obj in app.tables.items():
                if t_name.lower() == base.lower():
                    if suffix == '_list':
                        return auto_list_page(t_name, t_obj, getattr(app, 'media', None))
                    return auto_form_page(t_name, t_obj, app)
    return None


# ── Page resolution ─────────────────────────────────────────────────────────

AUTO = '$auto'


def _on_auto(app: Any, page_id: str, page: Dict[str, Any]) -> Dict[str, Any]:
    """A page declaring `$auto: true` starts from the generated one and merges on top.

    For the page that is almost the generated one: a command in the navigator,
    a title, with the columns still derived from the schema. Declared, never
    inferred — an explicit page without `$auto` replaces the generated one whole.

    Raises:
        ValueError: if no generated page answers to that id
    """
    base = resolve_auto_page(app, page_id)
    if base is None:
        raise ValueError(f"Page '{page_id}' declares {AUTO}, but no table "
                         f"answers to that id")
    base.pop('_auto', None)
    overlay = copy.deepcopy(page)
    overlay.pop(AUTO, None)
    deep_merge(base, overlay)
    return base


def _column_label(app: Any, model: Optional[str], field_expr: Any) -> Optional[str]:
    """The label a model declares for a list column's field, or None.

    `inizio` is a column of the view's model; `Operatore.nome as operatore` is
    a column of the joined one, and the alias does not change whose label it is.
    """
    if not isinstance(field_expr, str):
        return None
    name = field_expr.split(' as ')[0].strip()
    if '.' in name:
        model, name = name.split('.', 1)
    table = app.tables.get(model) if model else None
    if table is None:
        return None
    for col in table.effective_columns:
        if col.name == name:
            return col.attributes.get('label')
    return None


GRID_TYPES = ('table', 'tree', 'cards')


def _fill_titles(app: Any, obj: Any, model: Optional[str] = None) -> None:
    """Give every list column without a `title` the label its model declares.

    The generated list does it already; a written one should not have to repeat
    in YAML what the model says once. Walks the whole page, collection grids
    included: their model is the node's `model:`, filled into the view by
    `resolve_collections`, which runs first.
    """
    if isinstance(obj, list):
        for item in obj:
            _fill_titles(app, item, model)
        return
    if not isinstance(obj, dict):
        return
    source = obj.get('source')
    if isinstance(source, dict) and source.get('model'):
        model = source['model']
    # The views whose `columns` are grid columns: a tree is a grid, and cards
    # are the same rows (their details are labelled with these titles).
    is_table = obj.get('type') in GRID_TYPES and isinstance(obj.get('columns'), list)
    if is_table:
        for col in obj['columns']:
            if isinstance(col, dict) and 'title' not in col:
                label = _column_label(app, model, col.get('field'))
                if label:
                    col['title'] = label
    for key, value in obj.items():
        # A form's `columns` are groups of fields and may hold collections; a
        # table's are what was just filled.
        if not (is_table and key == 'columns'):
            _fill_titles(app, value, model)


def command_label(command_id: str) -> str:
    """The name of a command that declares none: its id as words, capitalised
    (`print_balance` is "Print balance")."""
    words = ' '.join(w for w in command_id.split('_') if w)
    return words[:1].upper() + words[1:]


def _complete_commands(obj: Any, endpoints: Optional[Dict[str, Any]]) -> None:
    """Drop every command, and every button of a field, whose endpoint is not
    registered, and give the others without a `label` the one their id spells,
    so that it is a string the server translates like the declared ones.

    An endpoint is missing when its module was not loaded: a plugin that lets
    an app go without printing (`optional:` in its config) declares the Print
    command all the same, and without `reports` the command is not there.
    `endpoints` None skips the filter: nothing has been loaded to compare with.
    """
    if isinstance(obj, list):
        for item in obj:
            _complete_commands(item, endpoints)
        return
    if not isinstance(obj, dict):
        return
    for key, value in obj.items():
        if key in ('commands', 'buttons') and isinstance(value, list):
            if endpoints is not None:
                value[:] = [cmd for cmd in value if not (
                    isinstance(cmd, dict) and isinstance(cmd.get('endpoint'), str)
                    and cmd['endpoint'] not in endpoints)]
            for cmd in value:
                if isinstance(cmd, dict) and isinstance(cmd.get('id'), str) and 'label' not in cmd:
                    cmd['label'] = command_label(cmd['id'])
        _complete_commands(value, endpoints)


def _fill_fields(app: Any, obj: Any, model: Optional[str] = None) -> None:
    """Put under every field of a written form the attributes its column declares.

    Column, then type, then field: the declared field wins, the model fills
    what it leaves unsaid (`UI_DATAFORM.md`). Without it a written form shows
    `operatore_id` with a number in a text box where the generated one shows
    "Operatore" in a lookup. Stops at a collection node: its grid and its row
    form belong to its own model.
    """
    if isinstance(obj, list):
        for item in obj:
            _fill_fields(app, item, model)
        return
    if not isinstance(obj, dict) or obj.get('type') == COLLECTION:
        return
    source = obj.get('source')
    if isinstance(source, dict) and source.get('model'):
        model = source['model']
    name = obj.get('name')
    table = app.tables.get(model) if model else None
    if isinstance(name, str) and table is not None and 'filler' not in obj:
        col = next((c for c in table.effective_columns if c.name == name), None)
        underneath = None
        if col is not None and not col.attributes.get('secret'):
            underneath = field_from_column(col)
        elif name in table.ref_sets:
            underneath = kitebase.refsets.field(app, table.ref_sets[name])
        if underneath is not None:
            declared = dict(obj)
            obj.clear()
            obj.update(underneath)
            obj.update(declared)
            return
    for value in obj.values():
        _fill_fields(app, value, model)


def _resolve(app: Any, page_id: str):
    """Return (page, collection map), or (None, {}) if no page answers to that id."""
    if page_id.startswith(AUTO_PREFIX):
        return resolve_auto_page(app, page_id), {}
    page = app.plugins.get(f'pages.{page_id}')
    if page is not None:
        resolved = app.plugins.resolve_refs(page)
        if resolved.get(AUTO):
            resolved = _on_auto(app, page_id, resolved)
        collections = resolve_collections(resolved, page_id)
        _fill_titles(app, resolved)
        dispatcher = getattr(app, 'dispatcher', None)
        _complete_commands(resolved, dispatcher.endpoints if dispatcher is not None else None)
        content = resolved.get('content')
        if isinstance(content, dict) and content.get('type', 'form') == 'form':
            _fill_fields(app, content)
        if isinstance(content, dict) and content.get('presets'):
            kitebase.presets.fill(app, content, field_from_column)
        stamp_scopes(resolved, page_id)
        return resolved, collections

    auto = resolve_auto_page(app, page_id)
    return auto, {}


# -- The scope of a list ------------------------------------------------------
#
# A `domain` is what makes a list the one its title says: "Customers" over the
# partners. The server applies it from its own descriptor, as it does for the
# collections of a tree: every `source` with a domain is stamped with where it
# sits in its page, the client sends the stamp back with the query, and the
# domain is read here again, never taken from the request. Without a stamp a
# query is one on its table, under the ACL: a domain says which list, not who
# may read what.

SCOPE = 'list_scope'


def stamp_scopes(page: Any, page_id: str, path: str = '') -> None:
    """Write on every source that declares a domain the reference to it."""
    if isinstance(page, list):
        for i, item in enumerate(page):
            stamp_scopes(item, page_id, f'{path}.{i}' if path else str(i))
        return
    if not isinstance(page, dict):
        return
    for key, value in page.items():
        where = f'{path}.{key}' if path else key
        if key == 'source' and isinstance(value, dict) and value.get('domain'):
            value[SCOPE] = f'{page_id}:{where}'
        stamp_scopes(value, page_id, where)


def _conditions_of(spec: Any) -> List[Any]:
    """A domain or a filter as a list of conditions: bare, a list, or {conditions}."""
    if spec in (None, '', [], {}):
        return []
    if isinstance(spec, list):
        return spec
    if isinstance(spec, dict) and 'conditions' in spec and 'op' not in spec:
        inner = spec['conditions']
        return inner if isinstance(inner, list) else [inner]
    return [spec]


def _with_trigger(value: Any, trigger: Dict[str, Any], ref: str) -> Any:
    """`$trigger.<field>` replaced by the value the client sent for it."""
    if isinstance(value, str) and '$trigger.' in value:
        def given(name: str) -> Any:
            if name not in trigger:
                raise Invalid(f"list_scope '{ref}': the domain needs trigger '{name}', "
                              f"which the query does not send")
            return trigger[name]
        exact = re.fullmatch(r'\$trigger\.(\w+)', value)
        if exact:
            return given(exact.group(1))
        return re.sub(r'\$trigger\.(\w+)', lambda m: str(given(m.group(1))), value)
    if isinstance(value, list):
        return [_with_trigger(v, trigger, ref) for v in value]
    if isinstance(value, dict):
        return {k: _with_trigger(v, trigger, ref) for k, v in value.items()}
    return value


def scope_domain(app: Any, scope: Any, table: Any) -> List[Any]:
    """The conditions of the domain a scope names, for a query on `table`.

    `scope` is `{ref, trigger}`: the stamp `stamp_scopes` wrote, and the values
    of the `$trigger` fields the domain names. A stamp that names no source of
    a page, or one of another table, is refused.
    """
    if not isinstance(scope, dict) or not isinstance(scope.get('ref'), str):
        raise Invalid("list_scope is {ref, trigger}, with the ref its page stamped on the source")
    ref = scope['ref']
    trigger = scope.get('trigger') or {}
    if not isinstance(trigger, dict):
        raise Invalid(f"list_scope '{ref}': trigger is a mapping of field to value")
    page_id, _sep, path = ref.partition(':')
    node = load_page(app, page_id) if page_id and path else None
    for step in path.split('.') if node is not None else ():
        if isinstance(node, list) and step.isdigit() and int(step) < len(node):
            node = node[int(step)]
        elif isinstance(node, dict):
            node = node.get(step)
        else:
            node = None
            break
    if not isinstance(node, dict) or node.get(SCOPE) != ref:
        raise Invalid(f"list_scope '{ref}' names no list with a domain")
    if node.get('model') != table:
        raise Invalid(f"list_scope '{ref}' is a list of {node.get('model')}, not of {table}")
    return _conditions_of(_with_trigger(strip_meta(node['domain']), trigger, ref))


def apply_scope(app: Any, query_def: Dict[str, Any]) -> Dict[str, Any]:
    """The query with the domain of its scope, if it has one, ANDed to its filters.

    The domain goes in as a group of its own beside what the client filtered:
    joined to a list that opens with `'op', 'or'` it would become one more
    branch of the disjunction, and widen the list instead of narrowing it.
    """
    if SCOPE not in query_def:
        return query_def
    query_def = dict(query_def)
    domain = scope_domain(app, query_def.pop(SCOPE), query_def.get('table'))
    filters = _conditions_of(query_def.get('filters'))
    query_def['filters'] = {'conditions': [domain, filters] if filters else domain}
    return query_def


@prepare_parameters
def requalify_call(params: Any) -> Any:
    """Every call passes here; one that carries a scope at its top is a command."""
    if isinstance(params, dict) and SCOPE in params:
        return requalify(kitebase.utils.get_app(), params)
    return params


def requalify(app: Any, params: Dict[str, Any]) -> Dict[str, Any]:
    """The parameters of a command given on a list with a domain, its rows checked.

    A command sends the rows it works on (`id`, `ids`, `view_ids`) and the
    scope of the list they were taken from. They are read again under that
    domain and under the ACL: a row outside either refuses the whole command,
    saying how many, rather than running it on part of what was asked. From
    the interface this happens only when a row left the list meanwhile.
    The endpoint receives the parameters without the scope.
    """
    if not isinstance(params, dict) or SCOPE not in params:
        return params
    params = dict(params)
    scope = params.pop(SCOPE)
    table = params.get('table')
    db_table = app.tables.get(table) if isinstance(table, str) else None
    if db_table is None:
        raise Invalid("list_scope: the command names no table its rows are of")
    domain = scope_domain(app, scope, table)

    asked = [params['id']] if params.get('id') is not None else []
    for key in ('ids', 'view_ids'):
        if isinstance(params.get(key), list):
            asked += params[key]
    if not asked:
        return params

    key = next(col.name for col in db_table.effective_columns
               if col.attributes.get('primary_key'))
    wanted = list(dict.fromkeys(asked))
    query = {'table': table, 'select': [key],
             'filters': {'conditions': [domain, [{key: ['in', wanted]}]]}}
    with app.get_session() as session:
        rows = DynamicQueryBuilder(session, app.models).execute_query(query, result_format='records')
    found = {row[key] for row in rows}
    outside = [k for k in wanted if k not in found]
    if len(wanted) == 1 and outside:
        raise Invalid(_('The row is not in this list any more: nothing was done. '
                        'Reload the list and try again'))
    if outside:
        raise Invalid(_f('{n} of the {total} rows are not in this list any more: '
                         'nothing was done. Reload the list and try again',
                         n=len(outside), total=len(wanted)))
    return params


def load_page(app: Any, page_id: str) -> Optional[Dict[str, Any]]:
    """Return a page descriptor with `$ref`s resolved and collection nodes completed.

    Explicit pages first, then the auto-generated fallback. Returns None when no
    page answers to that id — the caller decides whether that is a 404 or a
    refused save.
    """
    return _resolve(app, page_id)[0]


def resolve_form(app: Any, page_id: str, record_id: Any = None,
                 values: Optional[Dict[str, Any]] = None) -> str:
    """
    The page a record of this form opens on: the one its type names.

    A form that declares `form_from: type_id.form` hands its records to the
    form that the row its foreign key points to names in that column (a
    ledger entry opens on the form of its entry type). An empty column, or no
    type yet, keeps this form. The type is read from `values` when they carry
    it, the form of a record being created, else from the stored record.

    One step only: the form found is not resolved again, so the same record
    opens on the same form from wherever it is opened.
    """
    page = load_page(app, page_id)
    content = (page or {}).get('content')
    if not isinstance(content, dict) or not content.get('form_from'):
        return page_id
    model = (content.get('source') or {}).get('model')
    field, _, column = str(content['form_from']).partition('.')
    target = _foreign_table(app, model, field)
    if target is None or not column:
        return page_id

    with app.get_session() as session:
        if values is not None and field in values:
            key = values.get(field)
        elif record_id is not None:
            record = session.get(app.models[model], record_id)
            key = getattr(record, field, None) if record is not None else None
        else:
            return page_id
        if key is None:
            return page_id
        row = session.get(app.models[target], key)
        chosen = getattr(row, column, None) if row is not None else None

    if not chosen or chosen == page_id:
        return page_id
    if load_page(app, chosen) is None:
        raise NotFound(f"{target} {key} opens on the form '{chosen}', which does not exist")
    return chosen


def _foreign_table(app: Any, model: Optional[str], field: str) -> Optional[str]:
    """The table the foreign key `field` of `model` points to, or None."""
    table = app.tables.get(model) if model else None
    if table is None:
        return None
    for col in table.effective_columns:
        if col.name == field:
            fk = col.attributes.get('foreign_key') or {}
            target = fk.get('table')
            return target.name if target is not None else fk.get('target', '').partition('.')[0] or None
    return None


def page_aggregate(app: Any, page_id: str, _seen: frozenset = frozenset()) -> Aggregate:
    """Build the tree of tables a page allows to be written.

    Recursive: a collection's row form may declare collections of its own, so the
    tree spans pages. Recursion stops at a page already on the path — the contacts
    of a partner are partners, and expanding that forever would describe nothing.
    A payload that goes deeper is refused by name at the level where the map ends.

    A row form that does not exist stops the descent too, without complaint: which
    page opens a row is a question of interface, and a form nobody has written yet
    cannot be a reason to refuse a save.

    Raises:
        NotFound: if the page does not exist
        ValueError: if it declares no root model
    """
    page, collections = _resolve(app, page_id)
    if page is None:
        raise NotFound(f"Page not found: '{page_id}'")

    content = page.get('content') or {}
    model = (content.get('source') or {}).get('model')
    if not model:
        raise ValueError(f"Page '{page_id}' names no model to write")

    seen = _seen | {page_id}
    collections = _with_faces(app, content, collections, page_id, seen)
    aggregate = Aggregate(page=page_id, model=model, collections=collections)

    for coll in aggregate.collections.values():
        if coll.form not in seen:
            coll.collections = _collections_below(app, coll.form, seen)

    return aggregate


def _with_faces(app: Any, content: Dict[str, Any], collections: Dict[str, Collection],
                page_id: str, seen: frozenset) -> Dict[str, Collection]:
    """Add the collections declared by the faces this page opens behind a button.

    They merge at **this** level because a face is the same record seen with other
    fields — not a child. A face that names a collection this page already declares
    is refused: two nodes with one id would make the write contract ambiguous, and
    the payload names collections by id.
    """
    result = dict(collections)
    faces: List[str] = []
    _face_pages(content, faces)

    for ref in faces:
        if ref in seen:
            continue
        for cid, coll in _face_collections(app, ref, seen).items():
            if cid in result:
                raise ValueError(
                    f"Duplicate collection id '{cid}': page '{page_id}' and the face "
                    f"'{ref}' it opens both declare it")
            result[cid] = coll
    return result


def _face_collections(app: Any, page_id: str, seen: frozenset) -> Dict[str, Collection]:
    """The collections of a face, including those of the faces *it* opens."""
    page, collections = _resolve(app, page_id)
    if page is None:
        return {}
    return _with_faces(app, page.get('content') or {}, collections,
                       page_id, seen | {page_id})


def _collections_below(app: Any, page_id: str, seen: frozenset) -> Dict[str, Collection]:
    """The collections a row form declares, or none if there is no form to read.

    Absence is tolerated; a form that exists and is malformed still raises, because
    that one is a mistake somebody can fix.
    """
    page, _ = _resolve(app, page_id)
    if page is None:
        return {}
    if not ((page.get('content') or {}).get('source') or {}).get('model'):
        return {}
    return page_aggregate(app, page_id, seen).collections


# ── Access: what the current user may open ──────────────────────────────────
#
# Interface following security: the ports refuse whatever a descriptor asks
# beyond the user's permissions, and these take out of the descriptor what
# would only lead there — a menu entry, a command, a "Search more…".

def page_permissions(app: Any, page_id: str) -> Optional[List[str]]:
    """What opening a page asks: `<Model>.read` on the model it shows, then the
    page's own `access:`, which can only narrow. None when no page answers."""
    page = None if page_id.startswith(AUTO_PREFIX) else app.plugins.get(f'pages.{page_id}')
    if page is not None:
        page = app.plugins.resolve_refs(page)
        if page.get(AUTO):
            page = _on_auto(app, page_id, page)
    else:
        page = resolve_auto_page(app, page_id)
    if page is None:
        return None
    model = ((page.get('content') or {}).get('source') or {}).get('model')
    needs = [f'{model}.read'] if model else []
    return needs + access.declared(page.get('access'))


def can_open(app: Any, page_id: str) -> bool:
    """Whether the current user may open a page. One that does not exist asks
    nothing: it is a 404 for whoever follows it, and `check` reports it."""
    return all(access.can(p) for p in page_permissions(app, page_id) or [])


def lookup_page(field: Dict[str, Any]) -> Optional[str]:
    """The page a foreign key's "Search more..." opens: `lookup.page`, or the list
    of its table. None when the field is no foreign key, or the lookup is closed."""
    fk = field.get('foreign_key')
    if not isinstance(fk, dict) or not fk.get('target'):
        return None
    lookup = field.get('lookup') if isinstance(field.get('lookup'), dict) else {}
    page = lookup.get('page')
    if page is False:
        return None
    if isinstance(page, str) and page:
        return page
    return f"{str(fk['target']).lower()}_list"


def restrict_page(app: Any, page: Any) -> Any:
    """A resolved page as the current user receives it, in place: what they
    cannot use taken out (`restrict`), then the columns they cannot read
    (`restrict_columns`). Under `access.holding()`, as that set of permissions
    would receive it."""
    restrict(app, page)
    restrict_columns(app, page)
    return page


def restrict(app: Any, obj: Any, in_collection: bool = False) -> None:
    """Take out of a resolved page what the current user cannot use. In place,
    on the copy `get_page` is about to send:

    - commands, row actions, form buttons and those inside a field whose
      endpoint, page or `access:` is refused; a row action on `db` asks the permission of its method;
    - Add and Delete of a list on `T` without `T.create` / `T.delete`; Edit
      stays, it opens the record, and the form says whether it can be changed;
    - a form on `T` with neither `T.create` nor `T.update` is not editable;
    - the grid of a collection follows its root, like the save: a form that
      cannot be changed shows its rows read only, so nothing is hidden there;
    - the "Search more…" of foreign keys whose lookup page is closed
      (`lookup.page: false`);
    - side panels and tabs on a model the user cannot read, and a tab set left
      empty.
    """
    if isinstance(obj, list):
        for item in obj:
            restrict(app, item, in_collection)
        obj[:] = [item for item in obj
                  if not (isinstance(item, dict) and item.get('type') == BUTTON
                          and not _can_act(app, item))]
        return
    if not isinstance(obj, dict):
        return

    if isinstance(obj.get('name'), str):
        page = lookup_page(obj)
        if page is not None and not can_open(app, page):
            lookup = obj.get('lookup') if isinstance(obj.get('lookup'), dict) else {}
            obj['lookup'] = {**lookup, 'page': False}

    if obj.get('type') == COLLECTION:
        in_collection = True
    source = obj.get('source')
    model = source.get('model') if isinstance(source, dict) else None
    if isinstance(model, str) and not in_collection:
        if obj.get('type') == 'form':
            if not access.generic_writes(model) or not (
                    access.can(f'{model}.create') or access.can(f'{model}.update')):
                obj['policy'] = {**(obj.get('policy') or {}), 'editable': False}
        elif 'navigator' in obj or obj.get('type') in LIST_TYPES:
            _hide_gestures(obj, model)

    for key, value in obj.items():
        if key in ('commands', 'buttons') and isinstance(value, list):
            value[:] = [cmd for cmd in value if not isinstance(cmd, dict) or _can_act(app, cmd)]
        elif key == 'row' and isinstance(value, list):
            value[:] = [act for act in value if not isinstance(act, dict) or _can_act(app, act)]
        restrict(app, value, in_collection)
        if key in ('panels', 'tabs') and isinstance(value, list):
            value[:] = [item for item in value if not isinstance(item, dict) or _can_show(item)]


# The lists of a descriptor that hold its content: a container left without
# any of them, after its fields were taken out, has nothing left to show.
_CONTENT_LISTS = ('fields', 'columns', 'layout', 'pages', 'tabs', 'children')


def restrict_columns(app: Any, obj: Any, model: Optional[str] = None) -> bool:
    """
    The columns of a group, as the current user may use them. In place, on the
    copy `get_page` is about to send:

    - a field or a list column the user may not read goes, and so does a
      section, a column or a tab its removal leaves empty;
    - a field the user may read but not write becomes `readonly`.

    The model is the page's `source.model`, then the `model` of what lies
    below (a collection, what a card opens); a `Model.column` names its own.
    Returns whether `obj` was emptied, for the caller to take out.
    """
    if not isinstance(obj, dict):
        return False

    source = obj.get('source')
    if isinstance(source, dict) and source.get('model') in app.tables:
        model = source['model']
    elif obj.get('model') in app.tables:
        model = obj['model']

    for key in ('name', 'field'):
        if isinstance(obj.get(key), str) and model:
            owner, column = _column_of(app, model, obj[key])
            if column in access.unreadable_columns(owner, app):
                return True
            if key == 'name' and column in access.unwritable_columns(owner, app):
                obj['readonly'] = True
            return False

    emptied = False
    for key, value in obj.items():
        if isinstance(value, dict):
            restrict_columns(app, value, model)
        elif isinstance(value, list):
            before = len(value)
            value[:] = [item for item in value if not restrict_columns(app, item, model)]
            if before and not value and key in _CONTENT_LISTS:
                emptied = True
    return emptied and not any(obj.get(k) for k in _CONTENT_LISTS)


def _column_of(app: Any, model: str, name: str) -> Tuple[str, str]:
    """The model and the column a field names: `Book.cost`, or a column of
    `model`, the first step of a path (`member_id.name`) included."""
    head, _, rest = name.partition('.')
    if rest and head in app.tables:
        return head, rest.partition('.')[0]
    return model, head


# The views that are lists of rows, with a navigator unless they say `false`.
LIST_TYPES = ('table', 'tree', 'kanban', 'cards')


def _hide_gestures(view: Dict[str, Any], model: str) -> None:
    """Add and Delete of a list, hidden without the permission they need, or on
    a table the generic ports may not write (access.generic_writes)."""
    navigator = view.get('navigator', True)
    if navigator is False:
        return
    closed = not access.generic_writes(model)
    hidden = [gesture for gesture, action in (('add', 'create'), ('delete', 'delete'))
              if closed or not access.can(f'{model}.{action}')]
    if not hidden:
        return
    config = dict(navigator) if isinstance(navigator, dict) else {}
    config['hide'] = list(dict.fromkeys([*(config.get('hide') or []), *hidden]))
    view['navigator'] = config


def _can_show(area: Dict[str, Any]) -> bool:
    """A side panel or a tab: readable model, and a tab set not left empty."""
    model = (area.get('source') or {}).get('model') if isinstance(area.get('source'), dict) else None
    if model and not access.can(f'{model}.read'):
        return False
    return not (area.get('type') == 'tabs' and isinstance(area.get('tabs'), list)
                and not area['tabs'])


def _can_act(app: Any, item: Dict[str, Any]) -> bool:
    """A command, a row action or a button: what it calls or opens, and its own
    `access:`, which can only narrow."""
    params = item.get('params') if isinstance(item.get('params'), dict) else {}
    for key in ('endpoint', 'op'):
        endpoint = item.get(key)
        if not isinstance(endpoint, str):
            continue
        if endpoint == 'db' and params.get('method') in access.DB_METHODS and params.get('table'):
            if not access.can(f"{params['table']}.{access.DB_METHODS[params['method']]}"):
                return False
        elif not access.can_call(endpoint):
            return False
    opens = item.get('opens') if isinstance(item.get('opens'), dict) else {}
    for page in (item.get('panel'), opens.get('page')):
        if isinstance(page, str) and not can_open(app, page):
            return False
    return all(access.can(p) for p in access.declared(item.get('access')))
