"""
Friday v8 — Response Formatter (Layer 4)
=========================================
Enforces the strict 3-part response structure.

Structure (STRICT):
  1. Acknowledge  — only if needed, 1–3 words
                    "Got it." "On it." "Done."
  2. Core         — the actual result/answer/action
  3. Insight      — only if genuinely valuable, one short line

Rules:
  - COMMAND mode:       max 1 sentence (3–8 words preferred)
  - QUERY mode:         max 2 sentences (3 if complex)
  - CONVERSATION mode:  1–2 sentences, natural rhythm

  - No sentence > 12 words
  - No markdown — pure spoken English
  - Numbers spoken naturally (not "50%", not "3:00")
  - No technical jargon in the response field
  - Always ends with punctuation

This formatter runs AFTER the agent produces a response.
It does not change meaning — it shapes length and structure.

Key decisions made here:
  - Whether to trim (too long for mode)
  - Whether to remove markdown/formatting artifacts
  - Whether sentences are too long to speak naturally
  - Whether the response has a buried insight worth surfacing
"""

from __future__ import annotations

import re
from utils.logger import get_logger

log = get_logger(__name__)


# Sentence target lengths per mode
_MAX_SENTENCES = {
    "COMMAND":      1,
    "QUERY":        2,
    "CONVERSATION": 2,
}

_MAX_SENTENCES_COMPLEX = {
    "COMMAND":      2,
    "QUERY":        3,
    "CONVERSATION": 3,
}

# Max words per sentence before we split/trim
_MAX_WORDS_PER_SENTENCE = 20

# Markdown patterns to strip
_MARKDOWN_PATTERNS = [
    (r'\*\*(.+?)\*\*', r'\1'),    # **bold** → bold
    (r'\*(.+?)\*',     r'\1'),    # *italic* → italic
    (r'`(.+?)`',       r'\1'),    # `code` → code
    (r'^#{1,6}\s+',    r''),      # # Heading → (remove)
    (r'\[(.+?)\]\(.+?\)', r'\1'),  # [link](url) → link
    (r'^\s*[-*•]\s+',  r''),      # bullet points → (remove)
    (r'^\s*\d+\.\s+',  r''),      # numbered lists → (remove)
]

# Number-to-speech patterns (basic set)
_NUMBER_PATTERNS = [
    (r'(\d+)%',        lambda m: _percent_to_speech(m.group(1))),
    (r'(\d+):(\d{2})', lambda m: _time_to_speech(m.group(1), m.group(2))),
]


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def _percent_to_speech(n: str) -> str:
    val = int(n)
    if val == 100:
        return "one hundred percent"
    if val >= 50:
        return f"about {val} percent"
    return f"{val} percent"


def _time_to_speech(h: str, m: str) -> str:
    hour = int(h)
    minute = int(m)
    suffix = "AM" if hour < 12 else "PM"
    hour12 = hour if hour <= 12 else hour - 12
    if hour12 == 0:
        hour12 = 12
    if minute == 0:
        return f"{hour12} {suffix}"
    return f"{hour12}:{m} {suffix}"


def _split_sentences(text: str) -> list[str]:
    """Split text into sentences. Handles abbreviations reasonably well."""
    # Split on sentence-ending punctuation followed by whitespace or end
    parts = re.split(r'(?<=[.!?])\s+', text.strip())
    return [p.strip() for p in parts if p.strip()]


def _word_count(text: str) -> int:
    return len(text.split())


def _strip_markdown(text: str) -> str:
    result = text
    for pattern, replacement in _MARKDOWN_PATTERNS:
        result = re.sub(pattern, replacement, result, flags=re.MULTILINE)
    # Collapse multiple spaces/newlines into single space
    result = re.sub(r'\n+', ' ', result)
    result = re.sub(r'\s+', ' ', result)
    return result.strip()


def _naturalize_numbers(text: str) -> str:
    result = text
    for pattern, handler in _NUMBER_PATTERNS:
        result = re.sub(pattern, handler, result)
    return result


# ─────────────────────────────────────────────────────────────────────────────
# ResponseFormatter
# ─────────────────────────────────────────────────────────────────────────────

class ResponseFormatter:
    """
    Formats agent responses into Friday's strict 3-part structure.

    Applied AFTER the agent produces raw text.
    Applied BEFORE the EngagementLayer adds connectors/remarks.

    Stateless — can be called concurrently without issue.
    """

    def format(self,
               text: str,
               mode: str = "CONVERSATION",
               is_complex: bool = False,
               classification=None) -> str:
        """
        Format a raw agent response into the correct structure.

        Steps:
          1. Strip markdown / formatting artifacts
          2. Naturalize numbers for speech
          3. Split into sentences
          4. Enforce sentence limit for mode
          5. Check individual sentence lengths
          6. Reconstruct and clean up
        """
        if not text or not text.strip():
            return text

        # Step 1: Strip markdown
        result = _strip_markdown(text)

        # Step 2: Naturalize numbers
        result = _naturalize_numbers(result)

        # Step 3: Split into sentences
        sentences = _split_sentences(result)
        if not sentences:
            return text

        # Step 4: Enforce sentence limit
        max_s = (
            _MAX_SENTENCES_COMPLEX.get(mode, 3)
            if is_complex
            else _MAX_SENTENCES.get(mode, 2)
        )
        sentences = sentences[:max_s]

        # Step 5: Trim sentences that are too long
        trimmed = []
        for sentence in sentences:
            if _word_count(sentence) > _MAX_WORDS_PER_SENTENCE:
                trimmed.append(self._trim_sentence(sentence))
            else:
                trimmed.append(sentence)

        # Step 6: Reconstruct
        result = " ".join(trimmed)

        # Ensure ends with punctuation
        if result and result[-1] not in ".!?":
            result += "."

        # Ensure first letter is capitalised
        if result:
            result = result[0].upper() + result[1:]

        log.debug(
            f"[Formatter] {mode} | {len(sentences)} sentences | "
            f"'{result[:60]}'"
        )

        return result

    @staticmethod
    def _trim_sentence(sentence: str) -> str:
        """
        Trim a sentence that's too long.
        Strategy: take the first 15 words, end cleanly at a word boundary.
        """
        words = sentence.split()
        if len(words) <= _MAX_WORDS_PER_SENTENCE:
            return sentence

        trimmed = " ".join(words[:_MAX_WORDS_PER_SENTENCE])
        # If it doesn't end with punctuation, add ellipsis
        if trimmed[-1] not in ".!?":
            trimmed += "..."
        return trimmed

    def format_error(self, error_text: str, suggestion: str = "") -> str:
        """
        Format an error response.
        Always calm, brief, solution-oriented.
        """
        base = error_text.strip()
        if not base:
            base = "Something went wrong."

        # Strip markdown from error text
        base = _strip_markdown(base)

        # Errors get max 2 sentences
        sentences = _split_sentences(base)[:2]
        result = " ".join(sentences)

        if suggestion:
            sugg = _strip_markdown(suggestion.strip())
            result = result.rstrip(".!?") + ". " + sugg

        if result and result[-1] not in ".!?":
            result += "."

        return result

    def format_command_confirm(self, action: str, detail: str = "") -> str:
        """
        Format a simple command confirmation.
        1 sentence, past tense, 3–8 words.
        Examples: "Done." "Chrome is open." "Playing chill music."
        """
        if not action:
            return "Done."

        result = action.strip()
        result = _strip_markdown(result)

        # If it's already short and well-formed, return as is
        if _word_count(result) <= 8:
            if result[-1] not in ".!?":
                result += "."
            return result

        # Otherwise take just the first sentence
        sentences = _split_sentences(result)
        first = sentences[0] if sentences else result

        words = first.split()[:8]
        short = " ".join(words)
        if short[-1] not in ".!?":
            short += "."
        return short
