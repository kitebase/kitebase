"""
The buttons inside the price of a book: two ways to propose one.

The bench for the buttons of a field (UI_DATAFORM): both are proposals, so they
work on what the form holds and the price is written when the person saves.
"""
from decimal import ROUND_CEILING, Decimal

import kitebase
from sqlalchemy import func

from kitebase import access
from kitebase.endpoints import endpoint
from kitebase.flow import proposal


@endpoint('book_price_round', access=access.PER_TABLE)
@proposal('Book')
def book_price_round(ctx):
    """The price a shop would print: up to the next one that ends in .90."""
    price = ctx.record.get('price')
    if price is None:
        ctx.stay('Write a price first')
    tenth = Decimal('0.10')
    price = Decimal(str(price)) + tenth
    ctx.record['price'] = price.to_integral_value(ROUND_CEILING) - tenth


@endpoint('book_price_of_genre', access=access.PER_TABLE)
@proposal('Book')
def book_price_of_genre(ctx):
    """What the books of the same genre cost on average."""
    genre_id = ctx.record.get('genre_id')
    if genre_id is None:
        ctx.stay('Choose a genre first')
    Book = kitebase.utils.get_app().model.Book
    average = ctx.session.query(func.avg(Book.price)).filter(Book.genre_id == genre_id).scalar()
    if average is None:
        ctx.stay('No book of this genre has a price')
    ctx.record['price'] = round(Decimal(str(average)), 2)
