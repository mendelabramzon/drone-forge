"""Provider-agnostic LLM client seam. The engine never imports a vendor SDK."""

from __future__ import annotations

from typing import Protocol


class LLMClient(Protocol):
    def complete(self, system: str, user: str) -> str:
        """Return the model's text completion for a system+user prompt."""
        ...


class NullClient:
    """Default client: makes the dependency explicit instead of failing quietly."""

    def complete(self, system: str, user: str) -> str:  # noqa: ARG002
        raise RuntimeError(
            "no LLM client configured — pass any object with "
            ".complete(system, user) (e.g. a thin wrapper over your provider "
            "SDK) to the extractor/interviewer. The engine runs fully without "
            "one; only the advisory sidecar needs it."
        )
