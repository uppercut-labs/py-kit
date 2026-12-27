"""The one shape for words, captions and a whole transcript."""

from __future__ import annotations

from dataclasses import dataclass


class TranscriptError(ValueError):
    """A transcript or caption file that cannot be read, or captions that would not play."""


@dataclass(frozen=True)
class Word:
    """One spoken word. Times are milliseconds from the start of the recording."""

    text: str
    start_ms: int
    end_ms: int
    probability: float | None = None


@dataclass(frozen=True)
class Cue:
    """One caption: what is on screen, line by line, and when."""

    start_ms: int
    end_ms: int
    lines: tuple[str, ...]
    identifier: str | None = None

    @property
    def text(self) -> str:
        """The caption on one line."""
        return " ".join(self.lines)


@dataclass(frozen=True)
class Transcript:
    """What a file held. `words` is empty when it only had times for whole phrases, `phrases` when it only had words."""

    words: tuple[Word, ...]
    phrases: tuple[Cue, ...] = ()

    @property
    def text(self) -> str:
        """Everything that was said, on one line."""
        spoken: list[str] = [word.text for word in self.words] or [phrase.text for phrase in self.phrases]
        return " ".join(spoken)
