"""
ActionModule — abstract base all action modules must implement.

The router calls execute(action, params) and expects a string response.
If execute returns None or "", the router falls back to the LLM's response field.
"""

from abc import ABC, abstractmethod


class ActionModule(ABC):
    @abstractmethod
    def execute(self, action: str, params: dict) -> str:
        """
        Execute an action and return the spoken result string.
        Raise exceptions freely — the router catches and handles them.
        """
        ...
