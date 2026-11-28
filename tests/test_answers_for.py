"""An expression that answers for its own reads (access.answers_for): the
guard does not ask for the tables inside it, on the query and on a guarded
session alike, and still checks the columns it takes from the row around it,
so a mark never opens a column of the table queried."""
import pytest
from sqlalchemy import func, select

from kitebase import access

from test_refs import app, fresh_registry, policy  # noqa: F401  (fixtures)


def stamps_of(Book, Stamp, column):
    """How many stamps carry the book's `column`: a subquery on another table."""
    return (select(func.count(Stamp.id)).where(Stamp.code == getattr(Book, column))
            .correlate(Book).scalar_subquery())


def test_the_tables_inside_are_not_asked_for(app):
    Book, Stamp = app.models['Book'], app.models['Stamp']
    plain = select(Book.id, stamps_of(Book, Stamp, 'shelf'))
    marked = select(Book.id, access.answers_for(stamps_of(Book, Stamp, 'shelf')))
    assert set(access.columns_read(plain, app.models)) == {'Book', 'Stamp'}
    assert access.columns_read(marked, app.models) == {'Book': {'id', 'shelf'}}


def test_the_correlation_to_the_row_is_still_read(app):
    """The subquery compares with the book's title: the title is read."""
    Book, Stamp = app.models['Book'], app.models['Stamp']
    marked = select(Book.id, access.answers_for(stamps_of(Book, Stamp, 'title')))
    assert access.columns_read(marked, app.models) == {'Book': {'id', 'title'}}


def test_a_guarded_session_honours_the_mark(app):
    """As a report reads a virtual column: Book read, Stamp not."""
    policy({'Book.read': None})
    Book, Stamp = app.models['Book'], app.models['Stamp']
    with app.get_session() as session:
        access.guard_session(session)
        marked = select(Book.id, access.answers_for(stamps_of(Book, Stamp, 'shelf')))
        assert len(session.execute(marked).all()) == 2
        with pytest.raises(access.AccessDenied):
            session.execute(select(Book.id, stamps_of(Book, Stamp, 'shelf'))).all()
