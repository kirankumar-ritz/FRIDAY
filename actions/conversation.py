"""
Conversation Action — no-op module for pure conversational replies.

When the LLM decides no system action is needed (questions, chitchat,
clarifications), it sets action: "conversation" and puts the full reply
in the "response" field. The router passes that response to TTS directly.
This module just returns "" to signal "use the LLM response as-is".
"""

from actions.base import ActionModule


class ConversationAction(ActionModule):
    def execute(self, action: str, params: dict) -> str:
        # Return empty string — router uses intent["response"] as fallback
        return ""
