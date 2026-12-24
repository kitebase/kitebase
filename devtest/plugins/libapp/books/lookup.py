"""
A text the catalogue does not carry, fetched from a public source on request.

The bench for a call to the outside from a command of a list: the author's
biography from Wikipedia, through the author's Wikidata id; the book's
description from Open Library, through its ISBN. The sources are declared in
services.yaml (the plugin gateway). The command runs on the row
under the cursor and writes the record; a text already there is replaced only
once the person says so, the same command called again with `replace`.

While it waits for the source the command says so (`notify`): with the jobs
plugin the line shows beside the status bar. The same command on the ticked
books goes one book at a time, with a counter, and may be stopped between two
books: the ones done stay written. A batch over the whole catalogue would be a
job of its own, not a command.
"""
import re

import kitebase
from kitebase import access
from kitebase import errors
from kitebase.endpoints import endpoint
from kitebase.notify import notify

from gateway.services import ask


def _fetch(table: str, data: dict, column: str, what: str, find) -> dict:
    """The common path: the record, the question when it has a text, the call, the write."""
    access.check_table(table, 'update')
    record_id = data.get('id')
    if record_id is None:
        raise errors.Invalid('Select a row first')
    app = kitebase.utils.get_app()
    with app.get_session() as session:
        access.guard_session(session)
        record = session.get(getattr(app.model, table), record_id)
        if record is None:
            raise errors.NotFound(f'No {table.lower()} {record_id}')
        if getattr(record, column) and not data.get('replace'):
            return {'status': 'success', 'data': {
                'action': 'endpoint', 'op': data['$op'],
                'params': {'id': record_id, 'replace': True},
                'confirm': f'{what} is already there. Replace it?'}}
        notify(f'Fetching {what.lower()} of {_name(record)}')
        try:
            text, source = find(record)
        except errors.NotFound:
            raise errors.NotFound(f'No {what.lower()} found') from None
        setattr(record, column, text)
        session.commit()
    return {'status': 'success', 'data': {
        'message': f'{what} from {source}', 'touched': [record_id]}}


def _name(record) -> str:
    return getattr(record, 'title', None) or getattr(record, 'name', None) or str(record.id)


# ── Author: Wikidata -> Wikipedia ──────────────────────────────────────────────

# The Wikipedias of services.yaml
WIKIPEDIAS = ('en', 'it')


def _languages() -> list[str]:
    """The application's language first, English after it."""
    lang = kitebase.utils.get_app().plugins.config.get('locale') or 'en'
    return [lang for lang in dict.fromkeys((lang, 'en')) if lang in WIKIPEDIAS]


def _author_bio(author) -> tuple[str, str]:
    qid = author.wikidata
    if not qid:
        raise errors.Invalid('This author has no Wikidata id: a search by name is to come')
    sitelinks = ask('wikidata_entity', qid=qid)['entities'][qid].get('sitelinks', {})
    for lang in _languages():
        link = sitelinks.get(f'{lang}wiki')
        if link:
            text = ask(f'wikipedia_{lang}_intro', title=link['title'])['text']
            if text and text.strip():
                return text.strip(), f'Wikipedia ({lang})'
    raise errors.NotFound('No article')


@endpoint('author_fetch_bio', access=access.PER_TABLE)
def author_fetch_bio(data):
    """The list's command: the biography of the author under the cursor."""
    return _fetch('Author', {**data, '$op': 'author_fetch_bio'}, 'bio', 'Biography', _author_bio)


# ── Book: ISBN -> Open Library edition -> work ─────────────────────────────────

def _text(value) -> str:
    """Open Library writes a text as a string or as {type, value}."""
    return value.get('value', '') if isinstance(value, dict) else (value or '')


def _clean(text: str) -> str:
    """Without the notes Open Library appends: a rule, then sources and links."""
    text = re.split(r'\n\s*-{3,}', text)[0]
    text = re.sub(r'\(\[[^\]]*\]\[\d+\]\)', '', text)          # ([source][1])
    text = re.sub(r'^\s*\[\d+\]:.*$', '', text, flags=re.M)     # [1]: http://...
    return text.strip()


def _book_description(book) -> tuple[str, str]:
    isbn = (book.isbn or '').replace('-', '').replace(' ', '')
    if not isbn:
        raise errors.Invalid('This book has no ISBN')
    edition = ask('openlibrary_edition', isbn=isbn)
    text = _text(edition['description'])
    if not text and edition['work']:
        work = ask('openlibrary_work', work=edition['work'].rsplit('/', 1)[1])
        text = _text(work['description'])
    text = _clean(text)
    if not text:
        raise errors.NotFound('No description')
    return text, 'Open Library'


@endpoint('book_fetch_description', access=access.PER_TABLE)
def book_fetch_description(data):
    """The list's command: the description of the book under the cursor."""
    return _fetch('Book', {**data, '$op': 'book_fetch_description'}, 'description',
                  'Description', _book_description)


@endpoint('book_fetch_descriptions', access=access.PER_TABLE)
def book_fetch_descriptions(data):
    """
    The list's command on the ticked books: the description of each one that
    has none, one book at a time. A book already described is left as it is
    (one at a time asks before replacing). Cancellable between two books; each
    book is written as it is found, so a stop keeps what was done.
    """
    access.check_table('Book', 'update')
    ids = data.get('ids') or []
    if not ids:
        raise errors.Invalid('Tick the books first')
    app = kitebase.utils.get_app()
    found, missing, kept, touched = 0, 0, 0, []
    stopped = False
    try:
        for done, book_id in enumerate(ids):
            with app.get_session() as session:
                access.guard_session(session)
                book = session.get(app.model.Book, book_id)
                if book is None:
                    continue
                notify(f'Fetching description of {book.title}', done=done, total=len(ids),
                       cancellable=True)
                if book.description:
                    kept += 1
                    continue
                try:
                    text, _source = _book_description(book)
                except (errors.NotFound, errors.Invalid):
                    missing += 1
                    continue
                book.description = text
                session.commit()
                found += 1
                touched.append(book_id)
    except errors.Cancelled:
        stopped = True
    message = (f'{found} found, {missing} not found, {kept} already described'
               + (f', stopped after {found + missing + kept} of {len(ids)}' if stopped else ''))
    return {'status': 'success', 'data': {'message': message, 'touched': touched}}
