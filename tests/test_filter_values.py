"""A filter value must be a value of its column's type, or say why not.

`{"units_in_stock": ["<", "reorder_level"]}` compared the column with the text
'reorder_level', and on SQLite a number is always less than a text: the
condition held for every row, in silence. Text that reads as a number or a
boolean is converted; anything else is refused, naming the column. The defect
only shows when the query runs, so these tests execute it.
"""
import decimal

import pytest
from sqlalchemy import Boolean, Column, Float, Integer, Numeric, String, create_engine
from sqlalchemy.orm import Session, declarative_base

import kitebase.utils
from kitebase.querybuilder import DynamicQueryBuilder

Base = declarative_base()


class Product(Base):
    __tablename__ = 'product'
    id = Column(Integer, primary_key=True)
    name = Column(String)
    stock = Column(Integer)
    weight = Column(Float)
    price = Column(Numeric(10, 2))
    active = Column(Boolean)


class AppStub:
    query_behaviors = []


@pytest.fixture
def session(monkeypatch):
    monkeypatch.setattr(kitebase.utils, 'get_app', lambda: AppStub(), raising=False)
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        s.add_all([
            Product(id=1, name='bolt', stock=5, weight=0.5,
                    price=decimal.Decimal('1.20'), active=True),
            Product(id=2, name='nut', stock=50, weight=0.2,
                    price=decimal.Decimal('0.30'), active=False),
            Product(id=3, name='washer 12', stock=500, weight=0.1,
                    price=decimal.Decimal('0.05'), active=True),
        ])
        s.commit()
        yield s


def ids(session, conditions):
    builder = DynamicQueryBuilder(session=session, models={'Product': Product})
    query = builder.build_query({
        'table': 'Product',
        'select': ['id'],
        'filters': {'conditions': conditions},
        'order_by': ['id'],
    })
    return [row[0] for row in session.execute(query)]


def test_a_name_in_the_value_is_refused_not_matched(session):
    # Compared as text it would hold for every row: 5, 50 and 500 are all "less" than a text
    with pytest.raises(ValueError, match="'stock' holds a whole number.*'reorder_level'"):
        ids(session, [{'stock': ['<', 'reorder_level']}])


def test_numbers_written_as_text_compare_as_numbers(session):
    # As text, '100' sorts before '50': the comparison must be numeric
    assert ids(session, [{'stock': ['<', '100']}]) == [1, 2]
    assert ids(session, [{'weight': ['>=', '0.2']}]) == [1, 2]
    assert ids(session, [{'price': ['between', ['0.10', '1.00']]}]) == [2]
    assert ids(session, [{'stock': ['in', ['5', '500']]}]) == [1, 3]


def test_a_number_that_is_not_one_is_refused(session):
    with pytest.raises(ValueError, match="'weight' holds a number"):
        ids(session, [{'weight': ['>', '0,2']}])
    with pytest.raises(ValueError, match="'stock' holds a whole number"):
        ids(session, [{'stock': ['in', ['5', 'many']]}])


def test_booleans_take_their_words(session):
    assert ids(session, [{'active': ['=', 'true']}]) == [1, 3]
    assert ids(session, [{'active': ['=', '0']}]) == [2]
    with pytest.raises(ValueError, match="'active' holds true or false"):
        ids(session, [{'active': ['=', 'maybe']}])


def test_patterns_and_values_of_the_right_type_pass_unchanged(session):
    # A pattern is text whatever the column; a number stays a number
    assert ids(session, [{'name': ['ilike', '%12%']}]) == [3]
    assert ids(session, [{'stock': ['=', 50]}]) == [2]
