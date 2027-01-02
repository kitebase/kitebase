"""Deleting a row that others cite through a key with no collection back.

A foreign key with `backref: false` leaves the target nothing to walk, so the
refusal reads the declared keys: it says who uses the row, where the database
would quote the statement.
"""
import importlib.util

import pytest
import yaml

import kitebase.utils
from kitebase.app import App
from kitebase.endpoint_db import refuse_referenced
from kitebase.errors import Invalid
from kitebase.model_base import Base
from kitebase.plugins import PluginsManager
from kitebase.source import Generator

ID = {'name': 'id', 'type': 'Integer', 'primary_key': True, 'autoincrement': True}


def cites(**extra):
    return {'name': 'user_id', 'foreign_key': {'target': 'User.id', 'backref': False, **extra}}


MODEL = {
    'types': {'Authored': {'columns': [
        {'name': 'created_by_id', 'foreign_key': {'target': 'User.id', 'backref': False}}]}},
    'tables': {
        'User': {'name': 'users', 'label': 'User', 'display_field': 'name', 'mixins': ['Authored'],
                 'columns': [ID, {'name': 'name', 'type': 'String'}]},
        'Entry': {'name': 'entries', 'label': 'Entry', 'mixins': ['Authored'], 'columns': [ID]},
        'Soft': {'name': 'softs', 'columns': [ID, cites(constraint=False)]},
        'Emptied': {'name': 'emptied', 'columns': [ID, cites(ondelete='SET NULL')]},
    },
}


@pytest.fixture
def app(tmp_path, monkeypatch):
    plugin = tmp_path / 'plugins' / 'bench'
    plugin.mkdir(parents=True)
    (plugin / 'config.yaml').write_text(yaml.safe_dump({'name': 'bench', 'version': '0.0.1'}), encoding='utf-8')
    (plugin / 'model.yaml').write_text(yaml.safe_dump(MODEL), encoding='utf-8')
    cfg = tmp_path / 'config.yaml'
    cfg.write_text(yaml.safe_dump({'name': 'bench', 'plugins': ['plugins']}), encoding='utf-8')
    monkeypatch.chdir(tmp_path)

    manager = PluginsManager()
    manager.load_config(str(cfg))
    manager.load_plugins()
    instance = App()
    instance.calc_db(manager)
    source = tmp_path / 'model.py'
    Generator(instance).generate(filename=str(source))
    spec = importlib.util.spec_from_file_location('one_way_model', source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    instance.initialize_db(f'sqlite:///{tmp_path / "bench.sqlite"}', module, check_schema=False)
    monkeypatch.setattr(kitebase.utils, 'get_app', lambda: instance)
    yield instance
    Base.registry.dispose()
    Base.metadata.clear()


def delete(app, session, *rows):
    refuse_referenced(session, rows)
    for row in rows:
        session.delete(row)
    session.commit()


def test_the_refusal_names_who_uses_the_row_though_the_key_may_be_empty(app):
    User, Entry = app.find_model_class('User'), app.find_model_class('Entry')
    with app.get_session() as session:
        ann = User(name='Ann')
        session.add_all([ann, Entry(created_by=ann), Entry(created_by=ann), Entry()])
        session.commit()

        with pytest.raises(Invalid) as refused:
            delete(app, session, ann)

        assert 'Ann' in str(refused.value) and 'Entry (2)' in str(refused.value)


def test_a_row_nobody_cites_goes(app):
    User = app.find_model_class('User')
    with app.get_session() as session:
        ann = User(name='Ann')
        session.add(ann)
        session.commit()
        delete(app, session, ann)
        assert session.query(User).count() == 0


def test_rows_that_go_together_do_not_hold_each_other(app):
    User = app.find_model_class('User')
    with app.get_session() as session:
        ann = User(name='Ann')
        bob = User(name='Bob', created_by=ann)
        session.add_all([ann, bob])
        session.commit()
        delete(app, session, ann, bob)
        assert session.query(User).count() == 0


def test_a_key_the_database_lets_go_does_not_refuse(app):
    """A soft key keeps its value, `ondelete: SET NULL` loses it."""
    User, Soft, Emptied = (app.find_model_class(n) for n in ('User', 'Soft', 'Emptied'))
    with app.get_session() as session:
        ann = User(name='Ann')
        session.add(ann)
        session.flush()
        key = ann.id
        session.add_all([Soft(user_id=key), Emptied(user_id=key)])
        session.commit()
        delete(app, session, ann)
        session.expire_all()
        assert session.query(Soft).one().user_id == key
        assert session.query(Emptied).one().user_id is None
