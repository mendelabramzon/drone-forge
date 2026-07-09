"""Provider-agnostic LLM client seam. The engine never imports a vendor SDK."""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from droneforge.ai.audit import AIAuditLog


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


class TrackedClient:
    """Wraps any LLMClient and records every call in an AIAuditLog."""

    def __init__(
        self,
        inner: LLMClient,
        audit_log: AIAuditLog,
        model_id: str | None = None,
    ) -> None:
        self._inner = inner
        self._log = audit_log
        self._model_id = model_id

    def complete(
        self,
        system: str,
        user: str,
        prompt_id: str | None = None,
    ) -> str:
        from droneforge.ai.audit import AIOperation
        from droneforge.ai.prompts import _prompt_hash

        pid = prompt_id or "unknown"
        version = 0
        phash = _prompt_hash(system, user)

        # Try to resolve version from the registry
        if prompt_id is not None:
            try:
                from droneforge.ai.prompts import get_registry
                pv = get_registry().get(prompt_id)
                pid = pv.id
                version = pv.version
                phash = pv.content_hash
            except KeyError:
                pid = prompt_id
                version = 0

        t0 = time.monotonic()
        status = "success"
        error_msg = None
        result = ""

        try:
            result = self._inner.complete(system, user)
        except Exception as exc:
            status = "error"
            error_msg = str(exc)
            raise
        finally:
            elapsed_ms = int((time.monotonic() - t0) * 1000)
            # Estimate tokens from string length (rough: ~4 chars per token)
            input_tokens = (len(system) + len(user)) // 4
            output_tokens = len(result) // 4 if result else 0

            op = AIOperation(
                operation_id=str(uuid.uuid4()),
                timestamp_utc=datetime.now(UTC).isoformat(),
                prompt_id=pid,
                prompt_version=version,
                prompt_hash=phash,
                model_id=self._model_id,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                duration_ms=elapsed_ms,
                status=status,
                error=error_msg,
                result_summary=result[:200] if result else None,
            )
            self._log.record(op)

        return result
