"""Tests for the user-scope isolation guard (app.user_scope).

The guard is the multi-tenant safety baseline: a select on a user-scoped table
without a ``user_id`` (or primary-key) predicate must not execute. These tests
deliberately construct the query a careless endpoint would write and assert it
*raises*, then assert the legitimate paths still work -- and that every escape
hatch use is audited.
"""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app.db import State, User, make_database
from app.main import create_app
from app.user_scope import (REVIEWED_USER_SCOPED_TABLES, USER_SCOPED_TABLES,
                            UnsafeQueryError, clear_unscoped_events, for_user, install,
                            installed, scoped_tables, unscoped, unscoped_events)
from test_api import account, settings, client  # noqa: F401


def _two_users_with_states(app):
    """Two learners, each with their own learning state row for the same concept."""
    factory = app.state.factory
    with factory() as db:
        alice = User(name='alice', email='alice@scope.test', password_hash='x')
        bob = User(name='bob', email='bob@scope.test', password_hash='x')
        db.add_all([alice, bob])
        db.flush()
        db.add(State(user_id=alice.id, concept_id='fractions', data={'mastery': 0.9}))
        db.add(State(user_id=bob.id, concept_id='fractions', data={'mastery': 0.1}))
        db.commit()
        return alice.id, bob.id


def test_guard_is_installed(create_app_unused=None):
    assert installed(), 'the user-scope guard must be installed app-wide'
    # create_app -> make_database installs it; installing twice is a no-op.
    install()
    assert installed()


def test_unscoped_select_on_user_scoped_table_raises(settings):
    app = create_app(settings)
    with TestClient(app):
        _two_users_with_states(app)
        with app.state.factory() as db:
            # Exactly the query a forgotten user_id filter produces.
            with pytest.raises(UnsafeQueryError) as exc:
                list(db.scalars(select(State).where(State.concept_id == 'fractions')))
            assert 'learning_states' in str(exc.value)
            assert 'user_id' in str(exc.value)


def test_unscoped_select_without_any_where_raises(settings):
    app = create_app(settings)
    with TestClient(app):
        _two_users_with_states(app)
        with app.state.factory() as db:
            with pytest.raises(UnsafeQueryError):
                db.execute(select(State.concept_id, State.user_id).group_by(State.concept_id, State.user_id)).all()


def test_user_scoped_predicate_still_works_and_isolates(settings):
    app = create_app(settings)
    with TestClient(app):
        alice_id, bob_id = _two_users_with_states(app)
        with app.state.factory() as db:
            alice_rows = db.scalars(select(State).where(State.user_id == alice_id)).all()
            bob_rows = db.scalars(select(State).where(State.user_id == bob_id)).all()
        assert [row.data['mastery'] for row in alice_rows] == [0.9]
        assert [row.data['mastery'] for row in bob_rows] == [0.1]


def test_primary_key_lookup_is_allowed(settings):
    app = create_app(settings)
    with TestClient(app):
        alice_id, _ = _two_users_with_states(app)
        with app.state.factory() as db:
            row = db.scalar(select(State).where(State.user_id == alice_id))
            state_id = row.id
        with app.state.factory() as db:
            # An unguessable primary key is a legitimate scope.
            assert db.get(State, state_id).user_id == alice_id


def test_escape_hatch_runs_and_is_audited(settings):
    app = create_app(settings)
    with TestClient(app):
        _two_users_with_states(app)
        clear_unscoped_events()
        with app.state.factory() as db:
            with unscoped('operator export for a support ticket'):
                rows = db.scalars(select(State).where(State.concept_id == 'fractions')).all()
        assert len(rows) == 2
        events = unscoped_events()
        assert len(events) == 1
        assert events[0][1] == 'operator export for a support ticket'
        assert 'learning_states' in events[0][2]


def test_escape_hatch_requires_a_reason():
    with pytest.raises(ValueError):
        unscoped('   ')
    with pytest.raises(ValueError):
        unscoped('')


def test_guard_covers_the_whole_user_scoped_surface(settings):
    """Every guarded table name must actually exist in the schema.

    A renamed or dropped table in this list would silently stop being protected.
    """
    from app.db import Base
    real = set(Base.metadata.tables)
    missing = USER_SCOPED_TABLES - real
    assert not missing, f'USER_SCOPED_TABLES names tables that no longer exist: {sorted(missing)}'


def test_new_tables_are_guarded_without_manual_registration(settings):
    """A NOT NULL user_id is enough: new tables default-deny, not default-allow."""
    derived = scoped_tables() - REVIEWED_USER_SCOPED_TABLES
    assert {'playground_runs', 'procedure_runs'} <= derived


def test_insert_without_a_user_id_raises(settings):
    app = create_app(settings)
    with TestClient(app):
        with app.state.factory() as db:
            db.add(State(concept_id='fractions', data={'mastery': 0.4}))
            with pytest.raises(UnsafeQueryError) as exc:
                db.flush()
            assert 'INSERT' in str(exc.value)
            assert 'learning_states' in str(exc.value)


def test_for_user_rejects_a_different_owner(settings):
    app = create_app(settings)
    with TestClient(app):
        with app.state.factory() as db:
            with for_user('alice'):
                db.add(State(user_id='bob', concept_id='fractions', data={}))
                with pytest.raises(UnsafeQueryError) as exc:
                    db.flush()
            assert 'bob' in str(exc.value) or 'alice' in str(exc.value)


def test_bulk_update_without_a_scope_predicate_raises(settings):
    app = create_app(settings)
    with TestClient(app):
        _two_users_with_states(app)
        with app.state.factory() as db:
            with pytest.raises(UnsafeQueryError) as exc:
                db.query(State).filter(State.concept_id == 'fractions').update(
                    {'data': {'mastery': 0.5}}, synchronize_session=False)
            assert 'UPDATE' in str(exc.value)


def test_raw_sql_on_a_user_scoped_table_requires_an_audited_reason(settings):
    app = create_app(settings)
    with TestClient(app):
        with app.state.factory() as db:
            with pytest.raises(UnsafeQueryError) as exc:
                db.execute(text('SELECT id FROM learning_states'))
            assert 'Raw SQL' in str(exc.value)
        clear_unscoped_events()
        with app.state.factory() as db:
            with unscoped('operator export for a support ticket'):
                rows = db.execute(text('SELECT id FROM learning_states')).all()
        assert isinstance(rows, list)
        assert unscoped_events()[-1][1] == 'operator export for a support ticket'


def test_ddl_on_a_user_scoped_table_requires_an_audited_reason(settings):
    app = create_app(settings)
    with TestClient(app):
        ddl = text('CREATE INDEX IF NOT EXISTS scope_guard_probe ON learning_states (user_id)')
        with pytest.raises(UnsafeQueryError) as exc:
            with app.state.engine.begin() as connection:
                connection.execute(ddl)
        assert 'DDL' in str(exc.value)
        with unscoped('operator schema maintenance'):
            with app.state.engine.begin() as connection:
                connection.execute(ddl)


def test_live_api_traffic_runs_under_the_guard(client):
    """The normal authenticated API path keeps working end to end."""
    headers, value = account(client)
    q = client.get('/api/v1/questions/next', headers=headers, params={'mode': 'practice'}).json()
    payload = {'question_id': q['id'], 'option_id': None, 'receipt': q['receipt'],
               'client_event_id': 'scope-smoke-1', 'elapsed_seconds': 1.0}
    # Not answered correctly -- the point is the read path, not the grade.
    assert client.post('/api/v1/attempts', headers=headers, json=payload).status_code in (200, 422)
    assert client.get('/api/v1/dashboard', headers=headers).status_code == 200
    assert value['user']['status'] == 'active'
