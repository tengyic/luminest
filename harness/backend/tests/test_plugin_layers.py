"""Guards for the two plugin layers: tool manifest and learning strategies.

Both layers exist to make an architectural promise checkable:

* every tool the model can be offered has a declared layer and context gate;
* the learning science is swappable by Protocol, but the mastery rule is not --
  the recency-weighted replacement stays refused in code, not just in a document.
"""

from __future__ import annotations

import dataclasses

import pytest

from app import learning, strategies
from app.harness import toolbox, tool_manifest


# ---------------------------------------------------------------- tool manifest

def test_manifest_reconciles_with_registry():
    report = tool_manifest.audit(toolbox.REGISTRY)
    assert report['ok'], report
    assert report['declared'] == report['registered']
    assert not report['undeclared'] and not report['stale']


def test_manifest_declares_every_tool_layer():
    assert set(tool_manifest.LAYERS) == {
        'core', 'authoring', 'curation', 'presentation', 'board', 'media', 'realtime'}
    assert all(toolbox.REGISTRY[name][0].posture in toolbox.POSTURES
               for name in tool_manifest.POLICIES)
    described = tool_manifest.describe()
    assert described['schema'] == 'luminest.tool_manifest/1'
    assert set(described['tools']) == set(toolbox.REGISTRY)


def test_teacher_tools_are_not_advertised_to_a_learner():
    class User:
        role = 'learner'

    class Ctx:
        user = User()
        settings = None
        surface = ''

    specs = [toolbox.REGISTRY[name][0] for name in
             ('read_concept', 'check_understanding', 'whiteboard_write', 'find_game')]
    eligible = {spec.name for spec in tool_manifest.eligible_specs(specs, Ctx())}
    assert eligible == {'read_concept', 'check_understanding'}


def test_disabled_setting_is_not_advertised():
    class User:
        role = 'teacher'

    class Settings:
        media_enabled = False
        browser_enabled = False

    class Ctx:
        user = User()
        settings = Settings()
        surface = ''

    specs = [toolbox.REGISTRY[name][0] for name in ('find_image', 'compose_content')]
    assert [spec.name for spec in tool_manifest.eligible_specs(specs, Ctx())] == \
        ['compose_content']


def test_undeclared_tool_is_refused_at_advertisement():
    ghost = toolbox.ToolSpec('ghost_tool', 'Undeclared.', 'x: str', 'internal', 'y')
    ok, reason = tool_manifest.admissible(ghost, None)
    assert ok is False and 'not declared' in reason


def test_policy_rejects_unknown_layer():
    with pytest.raises(ValueError):
        tool_manifest.ToolPolicy('made_up_layer')


# ------------------------------------------------------------------- strategies

def test_default_strategy_delegates_to_original_learning(monkeypatch):
    monkeypatch.delenv('HARNESS_LEARNING_STRATEGY', raising=False)
    monkeypatch.setenv('HARNESS_ADAPTATION', '0')
    direct = learning._builtin_update({}, True, 20, 100)
    via_strategy = learning.update({}, True, 20, 100)
    assert via_strategy == direct


def test_injected_strategy_changes_decision(monkeypatch):
    class Spy:
        name = 'spy-strategy'
        version = '1.0'
        calls = 0

        def predict(self, state, item):
            return {'mastery': 0.5, 'recall': 0.5, 'evidence': 'spy'}

        def update(self, state, correct, elapsed, now):
            Spy.calls += 1
            return {'mastery': 0.5, 'spy': True}

        def recommend(self, states, questions, mode, calibration=None, target=0.7):
            return questions[0], 'spy'

        def template(self):
            return {'mastery': 'bkt', 'implementation': 'spy'}

    strategies.register(Spy())
    monkeypatch.setenv('HARNESS_LEARNING_STRATEGY', 'spy-strategy')
    monkeypatch.setenv('HARNESS_ADAPTATION', '0')
    try:
        assert learning.update({}, True, 1, 1) == {'mastery': 0.5, 'spy': True}
        assert learning.predict({}, {})['evidence'] == 'spy'
        assert Spy.calls == 1
        assert strategies.describe()['active'] == 'spy-strategy'
    finally:
        strategies.reset()
        monkeypatch.delenv('HARNESS_LEARNING_STRATEGY', raising=False)


def test_unknown_strategy_fails_closed():
    with pytest.raises(ValueError, match='Unknown learning strategy'):
        strategies.resolve('not-registered')


def test_frozen_snapshot_is_immutable_and_hash_bound():
    snap = strategies.snapshot()
    assert isinstance(snap, strategies.StrategySnapshot)
    assert snap.mastery_source == 'bkt'
    assert snap.as_dict()['digest'] == snap.digest
    assert strategies.freeze(strategies.resolve()).digest == snap.digest
    with pytest.raises(dataclasses.FrozenInstanceError):
        snap.digest = 'changed'


def test_recency_weighted_mastery_is_refused():
    with pytest.raises(ValueError, match='mastery source'):
        strategies.StrategySnapshot(name='x', version='1', template=(),
                                    mastery_source='recency', digest='x')

    class Recency:
        name = 'recency-mastery'
        version = '1.0'

        def predict(self, *a): return {}
        def update(self, *a): return {}
        def recommend(self, *a): return {}, ''
        def template(self): return {'mastery': 'recency_weighted'}

    with pytest.raises(ValueError, match='Recency-weighted mastery is refused'):
        strategies.register(Recency())


def test_model_status_discloses_strategy():
    status = learning.model_status()
    assert 'strategy' in status
    assert status['strategy']['mastery_source'] == 'bkt'
    assert status['strategy']['snapshot']['name'] == 'luminest-fsrs6-irt2pl-kst'
