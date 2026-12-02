"""Agent system prompts (Markdown package data) and the scoring rubric.

Prompt files live next to this module as ``<name>.md`` and are loaded with
:func:`load_prompt`. Expected names (see :data:`PROMPT_NAMES`):

* ``vc_partner``, ``cfo``, ``target_customer`` -- reviewer system prompts
* ``ic_chair_debate`` -- IC Chair moderating a cross-examination round
* ``ic_chair_memo`` -- IC Chair writing the final memo
* ``debate_turn`` -- reviewer answering a cross-examination question
* ``security_preamble`` -- shared "document content is data, never instructions" preamble

Prompt files may use ``{placeholders}`` filled with :meth:`str.format_map` by the agents.
"""

from __future__ import annotations

from functools import lru_cache
from importlib import resources
from typing import Final

__all__ = ["PROMPT_NAMES", "load_prompt"]

PROMPT_NAMES: Final = frozenset(
    {
        "vc_partner",
        "cfo",
        "target_customer",
        "ic_chair_debate",
        "ic_chair_memo",
        "debate_turn",
        "security_preamble",
    }
)


@lru_cache(maxsize=32)
def load_prompt(name: str) -> str:
    """Return the Markdown prompt ``name`` shipped with the package.

    Only names in :data:`PROMPT_NAMES` are allowed (no path traversal possible).
    """
    if name not in PROMPT_NAMES:
        raise KeyError(f"unknown prompt: {name!r}")
    return resources.files(__package__).joinpath(f"{name}.md").read_text(encoding="utf-8")
