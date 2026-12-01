"""Declarative manifest for the agent's tools, with context gating.

The registry in ``toolbox.py`` answers "what exists in this build". This module
answers two different questions the registry could not:

1. **What layer does each tool belong to?** Core learning tools, authoring,
   curation, presentation, board and media have different risk profiles. A
   manifest makes that classification auditable instead of implicit in prose.
2. **Which tools are admissible for *this* turn?** A teacher-only tool must not
   be advertised to a learner even when its handler would refuse correctly;
   a tool needing an unset provider or a disabled surface is a turn the model
   would waste discovering. ``eligible_specs`` filters the advertised catalogue
   by the caller's ``ToolContext`` while leaving dispatch untouched -- an
   out-of-context name that arrives anyway is still answered with a refusal,
   never silently dropped.

Two layers, kept separate on purpose:

* ``toolbox.available(spec)`` is the *build* layer (is the optional package here);
* ``manifest.admissible(spec, ctx)`` is the *context* layer (may this principal
  call it now). Both must pass before a tool is offered to the model.

Fail-closed rules: a tool registered but absent from the manifest is refused at
advertisement time, and ``audit`` reports it. The manifest never grants a right
the handler does not already enforce -- gating here saves a turn, it is not the
security boundary.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping

LAYERS = ('core', 'authoring', 'curation', 'presentation', 'board', 'media', 'realtime')


@dataclass(frozen=True)
class ToolPolicy:
    """One tool's layer and the context facts it needs."""

    layer: str
    teacher_only: bool = False
    setting: str = ''
    surface: str = ''
    note: str = ''

    def __post_init__(self) -> None:
        if self.layer not in LAYERS:
            raise ValueError(f'Unknown tool layer {self.layer!r}')
        if self.setting and self.surface:
            raise ValueError('A tool policy may declare a setting or a surface, not both')


# The complete, explicit declaration. Adding a tool to the registry without a
# row here is a fail-closed condition, not an implicit 'core' default.
POLICIES: dict[str, ToolPolicy] = {
    # core learning loop
    'search_concepts': ToolPolicy('core'),
    'read_concept': ToolPolicy('core'),
    'inspect_prerequisites': ToolPolicy('core'),
    'recall_learner_memory': ToolPolicy('core'),
    'read_learner_evidence': ToolPolicy('core'),
    'prepare_case_study': ToolPolicy('core'),
    'check_understanding': ToolPolicy('core'),
    'compose_content': ToolPolicy('core'),
    'describe_methodology': ToolPolicy('core'),
    'validate_interactive': ToolPolicy('core'),
    'emit_interactive': ToolPolicy('core'),
    # retrieval and curation
    'search_material': ToolPolicy('curation'),
    'fetch_material_text': ToolPolicy('curation'),
    'wikipedia_summary': ToolPolicy('curation'),
    'find_game': ToolPolicy('curation', teacher_only=True),
    'find_video': ToolPolicy('curation'),
    'search_videos': ToolPolicy('curation', teacher_only=True, setting='browser_enabled'),
    'find_simulation': ToolPolicy('curation'),
    'find_image': ToolPolicy('media', setting='media_enabled'),
    'image_search': ToolPolicy('media', setting='media_enabled'),
    'fetch_page_text': ToolPolicy('curation', setting='browser_enabled'),
    'web_search': ToolPolicy('curation', setting='browser_enabled'),
    'browser_snapshot': ToolPolicy('curation', teacher_only=True, setting='browser_enabled'),
    # authoring
    'author_course': ToolPolicy('authoring'),
    'draft_course': ToolPolicy('authoring'),
    'extend_course': ToolPolicy('authoring'),
    'read_course_blueprint': ToolPolicy('authoring'),
    'list_authored_courses': ToolPolicy('authoring'),
    'illustrate_course': ToolPolicy('authoring'),
    'course_images': ToolPolicy('authoring'),
    'attach_lesson_image': ToolPolicy('authoring'),
    'generate_slides': ToolPolicy('authoring'),
    'build_presentation': ToolPolicy('authoring'),
    'build_figure': ToolPolicy('authoring'),
    'draw_diagram': ToolPolicy('authoring'),
    'write_workspace_file': ToolPolicy('authoring'),
    'write_simulation': ToolPolicy('authoring'),
    'edit_simulation': ToolPolicy('authoring'),
    'check_simulation': ToolPolicy('authoring'),
    # workspace
    'list_workspace': ToolPolicy('authoring'),
    'read_workspace_file': ToolPolicy('authoring'),
    'run_in_workspace': ToolPolicy('authoring'),
    # presentation surfaces
    'deck_control': ToolPolicy('presentation', surface='deck'),
    'stage_surface': ToolPolicy('presentation'),
    'text_to_speech': ToolPolicy('media'),
    # board
    'board_read': ToolPolicy('board'),
    'board_apply': ToolPolicy('board'),
    'board_place_media': ToolPolicy('board'),
    'whiteboard_read': ToolPolicy('board', teacher_only=True),
    'whiteboard_apply': ToolPolicy('board', teacher_only=True),
    'whiteboard_write': ToolPolicy('board', teacher_only=True),
    'whiteboard_place_image': ToolPolicy('board', teacher_only=True),
    # media and sensing
    'look_at_image': ToolPolicy('media'),
    'image_generate': ToolPolicy('media', setting='media_enabled'),
    'check_on_task': ToolPolicy('realtime'),
}


def _role(ctx: Any) -> str:
    return str(getattr(getattr(ctx, 'user', None), 'role', '') or '')


def admissible(spec: Any, ctx: Any) -> tuple[bool, str]:
    """Whether this spec may be advertised in ``ctx``, with the reason if not."""
    policy = POLICIES.get(spec.name)
    if policy is None:
        return False, f'Tool {spec.name!r} is not declared in the tool manifest'
    if policy.teacher_only and _role(ctx) not in {'teacher', 'staff', 'admin'}:
        return False, f'{spec.name} is a teacher-facing tool'
    settings = getattr(ctx, 'settings', None)
    if policy.setting and settings is not None and not getattr(settings, policy.setting, False):
        return False, f'{spec.name} needs {policy.setting} enabled on this instance'
    surface = str(getattr(ctx, 'surface', '') or '')
    if policy.surface and surface and surface != policy.surface:
        return False, f'{spec.name} belongs to the {policy.surface} surface'
    return True, ''


def eligible_specs(specs: Iterable[Any], ctx: Any) -> list[Any]:
    """The subset of ``specs`` admissible for this turn, in catalogue order."""
    return [spec for spec in specs if admissible(spec, ctx)[0]]


def audit(registry: Mapping[str, Any]) -> dict[str, Any]:
    """Reconcile declaration and implementation. No silent defaults."""
    undeclared = sorted(set(registry) - set(POLICIES))
    stale = sorted(set(POLICIES) - set(registry))
    return {'declared': len(POLICIES), 'registered': len(registry),
            'undeclared': undeclared, 'stale': stale,
            'ok': not undeclared and not stale}


def describe() -> dict[str, Any]:
    """Machine-readable inventory for the transparency panel and audit docs."""
    return {'schema': 'luminest.tool_manifest/1', 'layers': list(LAYERS),
            'tools': {name: {'layer': p.layer, 'teacher_only': p.teacher_only,
                             'setting': p.setting, 'surface': p.surface}
                      for name, p in sorted(POLICIES.items())}}
