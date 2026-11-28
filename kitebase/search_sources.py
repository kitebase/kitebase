"""
More rows for the search box of a table, found by an index of its own.

The search box matches the declared search fields with ILIKE, in the database
of the application. Some text lives elsewhere: the words inside the files of a
document archive, kept in a full-text index the plugin builds and can always
rebuild. A search source is how such an index takes part: given what the user
typed, it answers with the keys of the rows it finds, and those become one
more branch of the search's OR.

The source only proposes keys. The query that uses them is the usual one, with
its filters, its behaviors and its record rules, so an index that knows nothing
of permissions cannot show a row the user may not see.

    def find_in_text(text):
        return index.match(text, limit=2000)     # primary keys of Document

    register_search_source('Document', find_in_text)

The keys travel as parameters of an IN: a source returns the rows worth
showing, ranked and bounded, not every row a common word appears in.
"""
from typing import Any, Callable, Iterable, Optional

from kitebase.registry import Registry, caller

SearchSource = Callable[[str], Optional[Iterable[Any]]]

_SOURCES: Registry[SearchSource] = Registry('search_sources', 'search source of table')


def register_search_source(table: str, source: SearchSource) -> None:
    """Add `source` to the search box of `table`, a model name.

    `source(text)` receives what the user typed, stripped, and returns the
    primary keys it finds, or None when it has nothing to say. One source per
    table.
    """
    _SOURCES.add(table, source, owner=caller())


def search_source(table: str) -> Optional[SearchSource]:
    """The source registered for `table`, or None."""
    return _SOURCES.get(table)
