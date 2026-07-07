"""AI sidecar (§5): advisory, never authoritative.

The copilot pattern, enforced structurally: every AI output lands either in a
human-review queue (datasheet extraction) or in an advisory channel (mission
interview drafts, log-triage hypotheses). Artifact generators read only the
design object; nothing in this package can write into it.
"""

from droneforge.ai.client import LLMClient, NullClient
from droneforge.ai.extractor import (
    approve_candidate,
    extraction_prompt,
    queue_candidate,
    review_queue,
)

__all__ = [
    "LLMClient", "NullClient", "extraction_prompt", "queue_candidate",
    "review_queue", "approve_candidate",
]
