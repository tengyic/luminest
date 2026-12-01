"""The replayable envelope for streamed agent events.

A streamed event is not a bare dict. It has an ``id`` the client can remember, a
``type`` that selects the renderer, and a ``payload`` that carries the data. The
legacy top-level fields are kept alongside the envelope so an older client keeps
working during migration; the envelope is additive, not a breaking rename.

We deliberately do **not** add sequence numbers or a gap-recovery protocol. A
client that reconnects can replay from the last remembered ``id``; a missing
event is visible in the transcript, not silently backfilled from a buffer nobody
owns.
"""

from __future__ import annotations

from typing import Any, Mapping
from uuid import uuid4

REQUIRED = ('id', 'type', 'payload')


def envelope(event_type: str, payload: Mapping[str, Any], *, event_id: str | None = None) -> dict[str, Any]:
    """Build a fresh envelope from an explicit type and payload."""
    if not event_type:
        raise ValueError('A streamed event needs a type')
    return {'id': event_id or uuid4().hex,
            'type': str(event_type),
            'payload': dict(payload)}


def normalize(event: Mapping[str, Any], *, event_id: str | None = None) -> dict[str, Any]:
    """Add the replay envelope to a legacy agent-loop event without dropping fields.

    ``agent_loop`` still emits its historical shape: ``type`` plus named fields.
    Wrapping at the transport boundary means the model-facing loop is unchanged
    while every wire event gains the three-field contract.
    """
    data = dict(event)
    event_type = str(data.get('type') or '')
    if not event_type:
        raise ValueError('A streamed event needs a type')
    if all(key in data for key in REQUIRED):
        return data
    legacy_payload = {key: value for key, value in data.items() if key != 'type'}
    wrapped = dict(data)
    # A legacy ``id`` belongs to the tool call, not to the replay record. Never
    # promote it: two tool calls in one turn can share an id while two streamed
    # events must not. An already-wrapped event is returned unchanged above.
    wrapped['id'] = event_id or uuid4().hex
    wrapped['payload'] = data['payload'] if 'payload' in data else legacy_payload
    return wrapped


def validate(event: Mapping[str, Any]) -> bool:
    """Whether ``event`` satisfies the envelope contract."""
    return all(key in event for key in REQUIRED) and bool(event.get('type'))
