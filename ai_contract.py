"""Types shared by the reading service and model adapters."""
from typing import Protocol


RESELECT = "このモデルまたは Thinking は利用できません。再選択してください。"


class Stopped(Exception):
    """A user cancelled the current turn."""


class AIClient(Protocol):
    models: list[dict]
    notice: str

    def ask(self, prompt: str, *, model="", effort="", session=None, images=(),
            schema=None, stop=None, emit=..., persistent=False) -> str | dict:
        """Return text or the requested JSON object. Emit cumulative text as it arrives."""
        ...
