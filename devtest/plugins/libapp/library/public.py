"""
What the site shows a stranger beyond the tables it may read.

The reviews of a book without who wrote them: the visitor of the site is
granted this endpoint (library.public_reviews), never Review.read, so the
members' names stay inside. The book is read first as the caller may: a book
the visitor does not see has no reviews to show.
"""
import kitebase
from kitebase.endpoints import endpoint


@endpoint('book_public_reviews', access='library.public_reviews')
def book_public_reviews(data):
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
