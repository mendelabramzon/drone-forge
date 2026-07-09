"""Prompt registry: versioned, content-hashed prompt management (AI audit trail)."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass


def _prompt_hash(system: str, user_template: str) -> str:
    blob = (system + "\n---\n" + user_template).encode()
    return "sha256:" + hashlib.sha256(blob).hexdigest()


@dataclass(frozen=True)
class PromptVersion:
    id: str               # e.g. "extraction-motor-v2"
    name: str             # e.g. "extraction-motor"
    version: int          # monotonic version number
    system: str           # system prompt text
    user_template: str    # user prompt template (with {placeholders})
    content_hash: str     # SHA-256 of system+user_template for drift detection


class PromptRegistry:
    """In-memory prompt registry with automatic version bumps on content change."""

    def __init__(self) -> None:
        # name -> list of PromptVersion (ordered by version)
        self._versions: dict[str, list[PromptVersion]] = {}

    def register(self, name: str, system: str, user_template: str) -> PromptVersion:
        """Register a prompt. Auto-increments version if content changed."""
        h = _prompt_hash(system, user_template)
        existing = self._versions.get(name, [])
        if existing and existing[-1].content_hash == h:
            return existing[-1]
        version = (existing[-1].version + 1) if existing else 1
        pv = PromptVersion(
            id=f"{name}-v{version}",
            name=name,
            version=version,
            system=system,
            user_template=user_template,
            content_hash=h,
        )
        self._versions.setdefault(name, []).append(pv)
        return pv

    def get(self, name: str) -> PromptVersion:
        """Get the latest version of a named prompt."""
        versions = self._versions.get(name)
        if not versions:
            raise KeyError(f"no prompt registered under '{name}'")
        return versions[-1]

    def get_version(self, name: str, version: int) -> PromptVersion:
        """Get a specific version of a named prompt."""
        versions = self._versions.get(name)
        if not versions:
            raise KeyError(f"no prompt registered under '{name}'")
        for pv in versions:
            if pv.version == version:
                return pv
        raise KeyError(f"no version {version} for prompt '{name}'")

    def all_prompts(self) -> list[PromptVersion]:
        """List all registered prompts (latest version of each)."""
        return [vs[-1] for vs in self._versions.values()]


# ---------------------------------------------------------------------------
# Module-level singleton, populated at import time
# ---------------------------------------------------------------------------
_registry = PromptRegistry()


def get_registry() -> PromptRegistry:
    return _registry


def _register_builtin_prompts() -> None:
    """Register prompts from extractor, interviewer, and copilot modules."""
    from droneforge.ai.extractor import _KIND_SCHEMAS, extraction_prompt

    # Extraction prompts — one per component kind
    for kind in _KIND_SCHEMAS:
        system, user = extraction_prompt(kind)
        _registry.register(f"extraction-{kind}", system, user)

    # Interview prompt
    from droneforge.ai.interviewer import INTERVIEW_SYSTEM
    _registry.register(
        "interview",
        INTERVIEW_SYSTEM,
        "{user_message}",
    )

    # Triage / copilot prompt
    from droneforge.ai.copilot import TRIAGE_SYSTEM
    _registry.register(
        "triage",
        TRIAGE_SYSTEM,
        "{log_excerpt}",
    )


_register_builtin_prompts()
