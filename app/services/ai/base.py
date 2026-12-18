"""Provider interface. Each AI task returns a validated pydantic model.

Real providers turn a task into a prompt and ask for JSON; the mock provider
answers the same tasks with offline heuristics so the app runs without a key.
"""
import json
import logging
from abc import ABC, abstractmethod
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from app.services.ai import prompts

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)


class AIError(RuntimeError):
    """The AI call failed in a way the user should hear about."""


def _extract_json(raw: str) -> str:
    """Models sometimes wrap JSON in ``` fences or add a sentence; keep the outermost object."""
    start, end = raw.find("{"), raw.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("no JSON object in response")
    return raw[start:end + 1]


class AIProvider(ABC):
    name: str = "base"

    def run(self, task: str, payload: dict, schema: type[T]) -> T:
        """Run one task. Invalid JSON gets exactly one retry with the error fed back."""
        system, user = prompts.build(task, payload, schema)
        error = ""
        for attempt in range(2):
            prompt = user if not error else (
                f"{user}\n\nYour previous answer was invalid: {error}\n"
                "Reply again with only the corrected JSON object."
            )
            raw = self.complete(system, prompt)
            try:
                return schema.model_validate(json.loads(_extract_json(raw)))
            except (ValueError, ValidationError) as exc:
                error = str(exc)[:800]
                log.warning("%s: invalid JSON for %s (attempt %d): %s", self.name, task, attempt + 1, error)
        raise AIError(f"The AI returned an invalid answer twice for step '{task}'. Please try again.")

    @abstractmethod
    def complete(self, system: str, user: str) -> str:
        """Send one prompt and return the raw text answer."""
