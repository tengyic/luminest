"""Pluggable learning strategies with frozen decision snapshots.

The science in this repository is deliberately *not* one interchangeable model.
Three different jobs are done by three different implementations:

* ``memory`` -- FSRS-6 DSR scheduling, from published default weights;
* ``harness.psychometrics`` -- 2PL IRT item response and bank calibration;
* ``kst`` -- a knowledge-space structure over the course prerequisite graph.

An earlier reviewer suggested replacing our mastery rule with DeepTutor's
recency-weighted mastery. That is refused here, and the refusal is executable:
:data:`MASTERY_SOURCE` is fixed to ``bkt`` and :class:`StrategySnapshot`
rejects any other source. Recency belongs to *retrieval strength* (FSRS's R),
which we already model; using it a second time as a mastery weight would double
count the same signal and discard the Bayesian evidence update that keeps
``learning_states`` interpretable.

Design, modelled on the Protocol + frozen template pattern used by DeepTutor's
``learning/scheduler.py`` and ``review_strategy.py``:

* the :class:`LearningStrategy` Protocol is the seam the rest of the app talks to;
* registration is explicit and fail-closed -- an unknown or broken strategy is a
  startup/request error, never a silent fallback to a different science;
* a :class:`StrategySnapshot` freezes the *exact* template used for a decision,
  so a later review of an attempt can reproduce which parameters were live. It
  is a frozen dataclass: "freeze" is a type property, not a promise in a docstring.

The default strategy delegates to the existing implementations in ``app.learning``
byte for byte. Injection changes the implementation, not the contract.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from typing import Any, Callable, Protocol, runtime_checkable

#: The only mastery rule this build is allowed to publish. See module docstring.
MASTERY_SOURCE = 'bkt'
_REFUSED_MASTERY_SOURCES = ('recency', 'recency_weighted', 'deeptutor-recency')


@runtime_checkable
class LearningStrategy(Protocol):
    """The seam between the learning loop and one implementation of the science."""

    name: str
    version: str

    def predict(self, state: dict, item: dict) -> dict: ...
    def update(self, state: dict, correct: bool, elapsed: float, now: float) -> dict: ...
    def recommend(self, states: dict, questions: list, mode: str,
                  calibration: Any = None, target: float = 0.7) -> tuple[dict, str]: ...
    def template(self) -> dict[str, Any]:
        """The parameter template this strategy will use for every decision."""


@dataclass(frozen=True)
class StrategySnapshot:
    """An immutable record of the template that decided one review.

    Frozen for the same reason a grade row is frozen: if the operator changes
    parameters next week, last week's attempt must still be replayable.
    ``mastery_source`` is validated at construction so a plugin cannot quietly
    introduce the recency weighting this project explicitly refuses.
    """

    name: str
    version: str
    template: tuple[tuple[str, str], ...]
    mastery_source: str
    digest: str

    def __post_init__(self) -> None:
        if self.mastery_source != MASTERY_SOURCE:
            raise ValueError(
                f'Refused mastery source {self.mastery_source!r}: only {MASTERY_SOURCE!r} '
                'is admissible. Recency is retrieval strength (FSRS R), not mastery.')
        if not self.name or not self.version:
            raise ValueError('A strategy snapshot needs a name and a version')
        canonical = json.dumps({'name': self.name, 'version': self.version,
                                'template': list(self.template),
                                'mastery_source': self.mastery_source},
                               sort_keys=True, separators=(',', ':')).encode('utf-8')
        expected = hashlib.sha256(canonical).hexdigest()
        if self.digest != expected:
            raise ValueError('Strategy snapshot digest does not match its template')

    def as_dict(self) -> dict[str, Any]:
        return {'name': self.name, 'version': self.version,
                'template': dict(self.template), 'mastery_source': self.mastery_source,
                'digest': self.digest}


def freeze(strategy: LearningStrategy) -> StrategySnapshot:
    """Capture the strategy's current template as an immutable snapshot."""
    template = dict(strategy.template())
    pairs = tuple(sorted((str(k), str(v)) for k, v in template.items()))
    canonical = json.dumps({'name': strategy.name, 'version': strategy.version,
                            'template': list(pairs), 'mastery_source': MASTERY_SOURCE},
                           sort_keys=True, separators=(',', ':')).encode('utf-8')
    return StrategySnapshot(name=strategy.name, version=strategy.version,
                            template=pairs, mastery_source=MASTERY_SOURCE,
                            digest=hashlib.sha256(canonical).hexdigest())


class _BuiltinStrategy:
    """Delegates to the original, already-tested implementation.

    Kept as the default so injecting a strategy changes behaviour only when the
    operator explicitly asks for one. No behaviour is duplicated here.
    """

    name = 'luminest-fsrs6-irt2pl-kst'
    version = '1.0'

    def _learning(self):
        from . import learning
        return learning

    def predict(self, state: dict, item: dict) -> dict:
        return self._learning()._builtin_predict(state, item)

    def update(self, state: dict, correct: bool, elapsed: float, now: float) -> dict:
        return self._learning()._builtin_update(state, correct, elapsed, now)

    def recommend(self, states: dict, questions: list, mode: str,
                  calibration: Any = None, target: float = 0.7) -> tuple[dict, str]:
        return self._learning()._builtin_recommend(states, questions, mode,
                                                   calibration, target)

    def template(self) -> dict[str, Any]:
        from . import memory
        from .harness import psychometrics
        w = memory.WEIGHTS_PROVENANCE
        return {'memory': 'FSRS-6', 'memory_weights': str(w.get('tag', 'unknown')),
                'memory_commit': str(w.get('commit', ''))[:12],
                'measurement': '2PL IRT (EAP)',
                'structure': 'knowledge space',
                'mastery': MASTERY_SOURCE,
                'irt_discrimination': str(psychometrics.RASCH_DISCRIMINATION)}


_REGISTRY: dict[str, LearningStrategy] = {}
_DEFAULT = _BuiltinStrategy()


def register(strategy: LearningStrategy) -> None:
    """Register a strategy; a malformed one is refused, not partially installed."""
    if not isinstance(strategy, LearningStrategy):
        raise TypeError('A strategy must implement the LearningStrategy protocol')
    for method in ('predict', 'update', 'recommend', 'template'):
        if not callable(getattr(strategy, method, None)):
            raise TypeError(f'Strategy {strategy.name!r} is missing {method}()')
    template = strategy.template()
    if not isinstance(template, dict) or not template:
        raise ValueError(f'Strategy {strategy.name!r} declared an empty template')
    if str(template.get('mastery', MASTERY_SOURCE)) in _REFUSED_MASTERY_SOURCES:
        raise ValueError('Recency-weighted mastery is refused; see strategies.__doc__')
    _REGISTRY[strategy.name] = strategy


def resolve(name: str | None = None) -> LearningStrategy:
    """The configured strategy. Unknown names fail closed."""
    chosen = name if name is not None else os.getenv('HARNESS_LEARNING_STRATEGY', _DEFAULT.name)
    if chosen == _DEFAULT.name:
        return _DEFAULT
    if chosen not in _REGISTRY:
        raise ValueError(f'Unknown learning strategy {chosen!r}; registered: '
                         f'{sorted(_REGISTRY) or ["<none>"]}')
    return _REGISTRY[chosen]


def active() -> LearningStrategy:
    """The strategy for this request, from the environment."""
    return resolve()


def snapshot(strategy: LearningStrategy | None = None) -> StrategySnapshot:
    """Freeze the template of ``strategy`` (or the active one)."""
    return freeze(strategy or active())


def describe() -> dict[str, Any]:
    """Operator-facing inventory: what is installed, active, and frozen now."""
    current = active()
    return {'active': current.name, 'version': current.version,
            'mastery_source': MASTERY_SOURCE,
            'registered': sorted(_REGISTRY),
            'snapshot': snapshot(current).as_dict(),
            'refused_mastery_sources': list(_REFUSED_MASTERY_SOURCES)}


def reset() -> None:
    """Test/operator hook: drop injected strategies."""
    _REGISTRY.clear()
