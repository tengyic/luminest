"""User-scope isolation guard: the multi-tenant safety baseline.

The product is multi-tenant from the first hosted Beta user onward, yet until this
module nothing *structural* stopped a query on user-owned tables from returning
another learner's rows. The only protection was the convention that every route
reaches for ``own_rows()`` -- a convention, not a constraint. One forgotten
``user_id`` filter in a new endpoint would leak learner data silently, and no test
would fail.

The guard turns the convention into a constraint. It hooks SQLAlchemy's
``do_orm_execute`` event for selects and ORM-enabled DML, ``before_flush`` for ORM
object writes (which do **not** pass through ``do_orm_execute``), and
``before_cursor_execute`` on application engines for DDL. The rules are:

* A **select** on a user-scoped table must be restricted to that table's
  ``user_id`` column or to its primary key (an unguessable row id), or run inside
  an explicit, audited ``unscoped()`` escape hatch.
* An **insert** must carry a non-null ``user_id``. An **update/delete** must carry
  a ``user_id`` or primary-key predicate. An ORM object write must likewise have
  a non-null ``user_id`` for a new row (or the row's already-loaded ``user_id``
  for a write to an existing row).
* **Raw SQL** through ``text()`` and **DDL** through an application engine cannot
  be predicate-checked reliably, so touching a user-scoped table there requires
  the same audited hatch. Schema bootstrap uses it once, with a reviewable reason.

What counts as user-scoped is *derived from the ORM metadata*: any table with a
``NOT NULL`` ``user_id`` column is guarded automatically, even if nobody remembered
to add it to the reviewed list. This is fail-closed for new tables. The reviewed
list keeps historical coverage for tables whose shape changes later; a deliberate
exception (nullable ``user_id``, ``actor_user_id`` as audit metadata) is excluded
by the shape rule and documented below.

Three deliberate allowances, each reasoned:

* **Primary-key lookups** (``db.get(Token, digest)``): the predicate is the row's
  primary key -- a SHA-256 digest of a secret or a random UUID. It cannot be
  guessed, so it cannot leak a stranger's row.
* **``unscoped()`` escape hatch**: some operations are cross-user *by design*
  (global question-difficulty calibration, credential lookup by digest, schema
  bootstrap). The hatch requires a reason string, logs a warning, and appends to
  :func:`unscoped_events`, which tests and the audit tooling assert on.
* **Operator tooling engines** (migrations, backup/restore scripts) construct their
  own engines and are deliberately not hooked here: schema migration is an
  administrative action, not an application write path. Application engines from
  ``app.db.make_database`` are hooked, including their DDL.

The hook installs on the ``Session`` class the first time ``app.db`` is imported,
so every session in the API, the scripts and the tests runs under the same rule.
A query that violates it raises :class:`UnsafeQueryError` -- loudly, in development
and production alike. A 500 on an unscoped query is the guard working; the fix is
to add the ``user_id`` predicate or take the audited hatch.
"""
from __future__ import annotations

import contextvars
import logging
import re
import time
from collections import deque

from sqlalchemy import Select, event
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import BinaryExpression, TextClause
from sqlalchemy.sql.schema import Table
from sqlalchemy.sql.visitors import traverse

log = logging.getLogger('luminfest.user_scope')

#: Tables reviewed as learner-owned. Kept separate from the metadata-derived set so a
#: future schema change that makes a column nullable cannot silently remove a guard.
#: New tables with a NOT NULL ``user_id`` are guarded without being listed here.
REVIEWED_USER_SCOPED_TABLES: frozenset[str] = frozenset({
    'tokens',                      # sessions
    'refresh_tokens',              # refresh credential chain
    'auth_tokens',                 # single-use verify/reset tokens
    'learning_states',             # per-concept mastery state
    'flashcards',                  # per-learner card deck (v9)
    'assessments',
    'receipts',                    # question leases
    'attempts',
    'messages',                    # tutor chat
    'projects',
    'telemetry_events',
    'memory_notes',
    'harness_runs',
    'training_consent_ledger',
    'consent_ledger',
    'user_preferences',            # PK is user_id
    'teacher_style_profiles',
    'invite_redemptions',
    'quota_counters',
    'experiment_assignments',
    'experiment_exposures',
    'usage_daily_rollup',          # PK includes user_id
    'project_grades',              # v12: human rubric judgements belong to the learner
    'interactive_artifacts',       # v13: model-emitted generated interactions
    'interactive_evidence',        # v13: append-only interaction frames
    'learner_concept_facets',      # v13: per-learner multi-dimensional concept state
    'learner_concept_edges',       # v13: per-learner typed concept relations
    'concept_evidence_ledger',     # v13: append-only provenance for facet updates
})

#: Deliberately NOT guarded (see module docstring): ``feedback`` and
#: ``usage_ledger`` have a nullable ``user_id``; ``feedback_events`` and
#: ``admin_audit_log`` carry ``actor_user_id`` as accountability metadata, not a
#: partition key; ``users``, ``cohorts``, ``beta_invites``, ``waitlist_signups``
#: and the rest are operator/admin domain tables.


def _metadata_scoped_tables() -> frozenset[str]:
    """Every mapped table with a NOT NULL ``user_id`` at this instant.

    Computed on demand rather than once at import: modules such as
    ``app.perspectives`` register extra mapped tables when they are imported, and
    a table that appears later must inherit the guard without a code change.
    """
    from .db import Base
    return frozenset(
        name for name, table in Base.metadata.tables.items()
        if any(column.name == 'user_id' and not column.nullable
               for column in table.columns))


USER_SCOPED_TABLES: frozenset[str] = REVIEWED_USER_SCOPED_TABLES | _metadata_scoped_tables()


def scoped_tables() -> frozenset[str]:
    """The live guard surface (reviewed list plus metadata-derived tables)."""
    return USER_SCOPED_TABLES | _metadata_scoped_tables()


class UnsafeQueryError(RuntimeError):
    """An operation on a user-scoped table ran without a scoping predicate."""


_current_reason: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    'luminfest_unscoped_reason', default=None)
#: Optional stronger check: when a caller knows the acting user, writes must name
#: that user. Routes that opt in use ``for_user(user.id)``; the structural rule
#: (a user_id must be present at all) applies unconditionally.
_current_user: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    'luminfest_scope_user', default=None)

#: Process-local audit trail of every operation allowed through the escape hatch.
#: ``unscoped()`` appends ``(epoch, reason, tables)``; tests assert on it and a
#: production deployment should ship it to the admin audit log.
_AUDIT: deque[tuple[float, str, tuple[str, ...]]] = deque(maxlen=1000)


class unscoped:
    """Explicitly allow cross-user operations on user-scoped tables, audited.

    Usage: ``with unscoped('global question calibration pooling'):``
    The reason is mandatory and is what makes the hatch reviewable: a code
    reviewer sees every place that deliberately crosses users, and the audit
    trail records every time one actually ran.
    """

    def __init__(self, reason: str):
        if not reason or not reason.strip():
            raise ValueError('unscoped() requires a non-empty reason')
        self.reason = reason.strip()

    def __enter__(self) -> 'unscoped':
        self._token = _current_reason.set(self.reason)
        return self

    def __exit__(self, *_exc) -> None:
        _current_reason.reset(self._token)


class for_user:
    """Bind the acting user for the enclosed writes.

    This is stricter than the default rule: every user_id written under this
    context must equal ``user_id``. It is available to routes that have already
    resolved the principal; scripts and internal helpers that deliberately act
    across users keep using :class:`unscoped` with a reason instead.
    """

    def __init__(self, user_id: str):
        if not user_id:
            raise ValueError('for_user() requires a non-empty user id')
        self.user_id = str(user_id)

    def __enter__(self) -> 'for_user':
        self._token = _current_user.set(self.user_id)
        return self

    def __exit__(self, *_exc) -> None:
        _current_user.reset(self._token)


def unscoped_events() -> list[tuple[float, str, tuple[str, ...]]]:
    """A copy of the escape-hatch audit trail (oldest first)."""
    return list(_AUDIT)


def clear_unscoped_events() -> None:
    _AUDIT.clear()


def _audit(reason: str, tables: set[str]) -> None:
    _AUDIT.append((time.time(), reason, tuple(sorted(tables))))
    # Schema setup emits one audited DDL per table/index; warning-level for those
    # would bury real cross-user reads in noise. Every reason stays in the trail.
    emit = log.info if reason.startswith(('schema bootstrap', 'test schema setup',
                                          'operator schema maintenance')) else log.warning
    emit('unscoped operation on %s permitted: %s', ', '.join(sorted(tables)), reason)


_PATTERN_CACHE: tuple[frozenset[str], re.Pattern] | None = None


def _table_pattern() -> re.Pattern:
    """One word-boundary regex for the current guard surface, cached by table set."""
    global _PATTERN_CACHE
    tables = scoped_tables()
    if _PATTERN_CACHE is None or _PATTERN_CACHE[0] != tables:
        _PATTERN_CACHE = (tables, re.compile(
            r'\b(?:' + '|'.join(re.escape(name) for name in sorted(tables)) + r')\b', re.I))
    return _PATTERN_CACHE[1]


def _tables_in(statement) -> set[str]:
    """Every concrete table the statement reads or writes, including joins."""
    names: set[str] = set()

    def visit_column(column):
        table = getattr(column, 'table', None)
        if isinstance(table, Table):
            names.add(table.name)

    def visit_table(table):
        if isinstance(table, Table):
            names.add(table.name)

    traverse(statement, {}, {'column': visit_column, 'table': visit_table})
    return names


def _tables_in_sql(sql: str) -> set[str]:
    return set(_table_pattern().findall(sql or ''))


def _scoped_by_predicate(statement, tables: set[str]) -> bool:
    """True when every listed table is constrained by a user_id or PK predicate."""
    whereclause = getattr(statement, 'whereclause', None)
    if whereclause is None:
        return False
    covered: set[str] = set()

    # ``traverse`` with a 'binary' visitor; each BinaryExpression is inspected for
    # a bare Column comparison naming user_id or the table's primary key.
    def check(binary):
        for side in (binary.left, binary.right):
            table = getattr(side, 'table', None)
            if not isinstance(table, Table):
                continue
            if side.name == 'user_id' or getattr(side, 'primary_key', False):
                covered.add(table.name)

    traverse(whereclause, {}, {'binary': check})
    return tables <= covered


def _written_user_ids(statement, params) -> list:
    """The user_id values an INSERT/UPDATE statement will write, if discoverable."""
    values = getattr(statement, '_values', None)
    found: list = []
    if isinstance(values, dict) and 'user_id' in values:
        found.append(values['user_id'])
    if isinstance(params, dict) and 'user_id' in params:
        found.append(params['user_id'])
    elif isinstance(params, (list, tuple)):
        found.extend(row.get('user_id') for row in params
                     if isinstance(row, dict) and 'user_id' in row)
    try:
        compiled = statement.compile()
        if 'user_id' in compiled.params:
            found.append(compiled.params['user_id'])
    except Exception:  # a dialect-specific bind must not bypass the guard
        found.append(None)
    return found


def _check_written_user_ids(tables: set[str], values: list, statement_kind: str) -> None:
    if not tables:
        return
    reason = _current_reason.get()
    if reason is not None:
        _audit(reason, tables)
        return
    if not values or any(value is None for value in values):
        raise UnsafeQueryError(
            f'{statement_kind} on user-scoped table(s) {", ".join(sorted(tables))} '
            'without a non-null user_id. Add the column (e.g. user_id=user.id) or '
            'wrap the operation in user_scope.unscoped(reason) if it is '
            'cross-user by design.')
    acting = _current_user.get()
    if acting is not None and any(str(value) != acting for value in values):
        raise UnsafeQueryError(
            f'{statement_kind} on user-scoped table(s) {", ".join(sorted(tables))} '
            f'writes a user_id other than the resolved principal {acting}.')


def _guard_flush(session, flush_context=None, instances=None) -> None:
    """Guard ORM object writes: ``Session.flush`` bypasses ``do_orm_execute``."""
    tables: set[str] = set()
    values: list = []
    for obj in list(session.new):
        table = getattr(obj, '__table__', None)
        if table is None or table.name not in scoped_tables():
            continue
        tables.add(table.name)
        values.append(getattr(obj, 'user_id', None))
    _check_written_user_ids(tables, values, 'INSERT')

    write_tables: set[str] = set()
    checked: list = []
    for obj in list(session.dirty) + list(session.deleted):
        table = getattr(obj, '__table__', None)
        if table is None or table.name not in scoped_tables():
            continue
        write_tables.add(table.name)
        # A loaded user_id is a scope assertion; an unloaded one on an existing row
        # is fine because the row is selected by its unguessable primary key.
        if 'user_id' in obj.__dict__:
            checked.append(obj.__dict__['user_id'])
    reason = _current_reason.get()
    if reason is not None:
        if write_tables:
            _audit(reason, write_tables)
        return
    if any(value is None for value in checked):
        raise UnsafeQueryError(
            'UPDATE/DELETE on user-scoped table(s) %s with a null user_id. '
            'Restore the row owner or wrap the operation in '
            'user_scope.unscoped(reason).' % ', '.join(sorted(write_tables)))
    acting = _current_user.get()
    if acting is not None and any(str(value) != acting for value in checked):
        raise UnsafeQueryError(
            'UPDATE/DELETE on user-scoped table(s) %s targets a different user '
            'than the resolved principal %s.' % (', '.join(sorted(write_tables)), acting))


def _guard_execute(orm_context) -> None:
    statement = orm_context.statement
    reason = _current_reason.get()

    if isinstance(statement, TextClause):
        tables = _tables_in_sql(statement.text) & scoped_tables()
        if not tables:
            return
        if reason is None:
            raise UnsafeQueryError(
                'Raw SQL touches user-scoped table(s) %s. Predicates cannot be '
                'verified on a TextClause; add an ORM statement or wrap the '
                'operation in user_scope.unscoped(reason).' % ', '.join(sorted(tables)))
        _audit(reason, tables)
        return

    tables = _tables_in(statement) & scoped_tables()
    if not tables:
        return

    if orm_context.is_select:
        if reason is not None:
            _audit(reason, tables)
            return
        if _scoped_by_predicate(statement, tables):
            return
        raise UnsafeQueryError(
            'SELECT on user-scoped table(s) %s without a user_id or primary-key '
            'predicate. Add the predicate (e.g. .where(cls.user_id == user.id)) or '
            'wrap the read in user_scope.unscoped(reason) if it is cross-user by '
            'design.' % ', '.join(sorted(tables)))

    if orm_context.is_insert:
        _check_written_user_ids(tables, _written_user_ids(
            statement, orm_context.parameters), 'INSERT')
        return

    if orm_context.is_update or orm_context.is_delete:
        kind = 'UPDATE' if orm_context.is_update else 'DELETE'
        if reason is not None:
            _audit(reason, tables)
            return
        if not _scoped_by_predicate(statement, tables):
            raise UnsafeQueryError(
                f'{kind} on user-scoped table(s) {", ".join(sorted(tables))} '
                'without a user_id or primary-key predicate. Add the predicate or '
                'wrap the operation in user_scope.unscoped(reason).')
        return


_DDL_RE = re.compile(r'^\s*(CREATE|ALTER|DROP|TRUNCATE|REINDEX|VACUUM)\b', re.I)


def _guard_cursor(_conn, _cursor, sql: str, _params, _context, _many) -> None:
    """DDL guard on application engines. Data DML is guarded at the Session layer."""
    if not _DDL_RE.match(sql or ''):
        return
    tables = _tables_in_sql(sql) & scoped_tables()
    if not tables:
        return
    reason = _current_reason.get()
    if reason is None:
        raise UnsafeQueryError(
            'DDL on user-scoped table(s) %s without an audited reason. Schema '
            'changes are operator actions: wrap them in '
            'user_scope.unscoped("schema change ...").' % ', '.join(sorted(tables)))
    _audit(reason, tables)


_INSTALLED = False
_ENGINES: set[int] = set()


def install() -> None:
    """Attach the guard to the ORM ``Session`` class, once per process."""
    global _INSTALLED
    if _INSTALLED:
        return
    event.listen(Session, 'do_orm_execute', _guard_execute)
    event.listen(Session, 'before_flush', _guard_flush)
    _INSTALLED = True


def install_engine(engine) -> None:
    """Hook DDL on an application engine (idempotent per engine)."""
    identity = id(engine)
    if identity in _ENGINES:
        return
    event.listen(engine, 'before_cursor_execute', _guard_cursor)
    _ENGINES.add(identity)


def installed() -> bool:
    return _INSTALLED


# The guard is a process-wide safety baseline, not a feature switched on by a
# particular app instance. Installing at import time means a module that imports
# ``user_scope`` for a helper cannot forget to install it before its first query.
install()
