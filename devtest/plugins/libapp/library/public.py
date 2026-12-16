"""
What the site shows a stranger beyond the tables it may read.

The reviews of a book without who wrote them: the visitor of the site is
granted this endpoint (library.public_reviews), never Review.read, so the
members' names stay inside. The book is read first as the caller may: a book
the visitor does not see has no reviews to show.

The figures of the library (library.public_stats), for the site's widget
library_stats (site/widgets): counts of the loans, never a loan, and the best and worst reviews of
the books the caller sees, again without their authors.
"""
import kitebase
from kitebase import apptime
from kitebase.endpoints import endpoint
from kitebase.errors import Invalid


@endpoint('book_public_reviews', access='library.public_reviews')
def book_public_reviews(data):
    """What was written of a book, `book_id`, without who wrote it, the best first."""
    app = kitebase.utils.get_app()
    book = app.call('query', {'format': 'records', 'query': {
        'table': 'Book', 'select': ['id'],
        'filters': {'conditions': [{'id': data.get('book_id')}]}}})
    if book.get('status') != 'success' or not book.get('data'):
        return []
    Review = app.model.Review
    with app.get_session() as session:
        rows = (session.query(Review.rating, Review.comment, Review.review_date)
                .filter(Review.book_id == book['data'][0]['id'], Review.comment.isnot(None))
                .order_by(Review.rating.desc(), Review.review_date.desc()).all())
    return [{'rating': rating, 'comment': comment, 'date': date.isoformat()}
            for rating, comment, date in rows]


def _visible_books(app):
    """The ids and titles of the books the caller may read."""
    reply = app.call('query', {'format': 'records', 'query': {
        'table': 'Book', 'select': ['id', 'title']}})
    if reply.get('status') != 'success':
        return {}
    return {row['id']: row['title'] for row in reply['data']}


@endpoint('library_site_stats', access='library.public_stats')
def library_site_stats(data):
    """`show: loans` the books on the shelf, out and overdue; `show: reviews`
    the three best and the three worst comments."""
    app = kitebase.utils.get_app()
    books = _visible_books(app)
    Loan, Review = app.model.Loan, app.model.Review
    show = data.get('show') or 'loans'
    with app.get_session() as session:
        if show == 'loans':
            out = session.query(Loan).filter(Loan.returned_at.is_(None))
            return {'books': len(books), 'out': out.count(),
                    'overdue': out.filter(Loan.due_date < apptime.now()).count()}
        if show == 'reviews':
            def three(*order):
                rows = (session.query(Review.rating, Review.comment, Review.book_id)
                        .filter(Review.book_id.in_(list(books)), Review.comment.isnot(None))
                        .order_by(*order).limit(3).all())
                return [{'rating': r, 'comment': c, 'title': books[b]} for r, c, b in rows]
            return {'best': three(Review.rating.desc(), Review.review_date.desc()),
                    'worst': three(Review.rating.asc(), Review.review_date.desc())}
    raise Invalid("'show' is loans or reviews")
