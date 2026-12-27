"""Whether a recording can be used: the words against the script, and the sound itself."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal, TypeAlias

from uppercut_transcript import Word

from .compare import Difference, Kind, LineResult, ScriptLine, compare
from .levels import Levels, SpeechCheckError

SoundKind: TypeAlias = Literal[
    "silent",
    "clipped start",
    "clipped end",
    "silence at the start",
    "silence at the end",
    "pause",
    "clipping",
    "slow",
    "fast",
]
NEVER_FAILS: Final[frozenset[Kind]] = frozenset({"spelling"})
FEWEST_WORDS_FOR_PACE: Final[int] = 5


@dataclass(frozen=True)
class Limits:
    """What a recording may get away with."""

    max_error_rate: float = 0.0
    """A line with at most this share of wrong words passes, unless a name is wrong in it."""
    max_extra_words: int = 3
    """Recognisers invent words over pauses, so this many words in a row that the script does not have only get a note."""
    allowed: frozenset[Kind] = frozenset()
    """Kinds of difference that never fail a line, such as `contraction`."""
    silence_db: float = -45.0
    """Anything quieter counts as silence."""
    max_edge_silence_ms: int = 2000
    max_pause_ms: int = 2000
    pace_wpm: tuple[float, float] = (120.0, 200.0)

    def __post_init__(self) -> None:
        if not 0 <= self.max_error_rate <= 1 or not self.pace_wpm[0] <= self.pace_wpm[1]:
            raise SpeechCheckError("max_error_rate goes from 0 to 1, and the slowest pace comes before the fastest")


DEFAULT_LIMITS: Final[Limits] = Limits()


@dataclass(frozen=True)
class SoundProblem:
    """Something wrong with the sound, whatever the words are."""

    kind: SoundKind
    at_ms: int
    detail: str


@dataclass(frozen=True)
class SpeechReport:
    """The result of one check."""

    lines: tuple[LineResult, ...]
    failed: tuple[LineResult, ...]
    """The lines to record again."""
    sound: tuple[SoundProblem, ...]
    pace_wpm: float | None
    """Words of the script a minute, from the first sound to the last. None without a recording."""

    @property
    def passed(self) -> bool:
        """Whether nothing failed, in the words or in the sound."""
        return not self.failed and not self.sound


def check_speech(
    script: Sequence[ScriptLine | str],
    words: Sequence[Word],
    levels: Levels | None = None,
    *,
    names: Collection[str] = (),
    same_as: Mapping[str, str] | None = None,
    limits: Limits = DEFAULT_LIMITS,
) -> SpeechReport:
    """Checks the words a recogniser heard against the script, and the recording's levels when they are given.

    A difference is a place to listen to, not proof of a bad take: the recogniser can be the one that is wrong.
    """
    lines: list[ScriptLine] = [
        line if isinstance(line, ScriptLine) else ScriptLine(str(number), line) for number, line in enumerate(script, 1)
    ]
    lines = [line for line in lines if line.text.strip()]
    results: tuple[LineResult, ...] = compare(lines, words, names=names, same_as=same_as)
    pace: float | None = None if levels is None else _pace(lines, levels, limits)
    return SpeechReport(
        results,
        tuple(result for result in results if _fails(result, limits)),
        () if levels is None else _sound_problems(levels, pace, sum(r.word_count for r in results), limits),
        pace,
    )


def failing(result: LineResult, limits: Limits = DEFAULT_LIMITS) -> tuple[Difference, ...]:
    """The differences of a line that count against it."""
    return tuple(difference for difference in result.differences if _counts(difference, limits))


def best_take(takes: Mapping[str, SpeechReport], target_wpm: float = 160.0) -> str:
    """The name of the take to use: one that says the script, then one with nothing wrong in the sound, then the one
    whose pace is nearest to `target_wpm`. The earlier take wins a tie."""
    if not takes:
        raise SpeechCheckError("there are no takes to choose from")

    def rank(name: str) -> tuple[int, int, float]:
        report: SpeechReport = takes[name]
        away: float = 0.0 if report.pace_wpm is None else abs(report.pace_wpm - target_wpm)
        return len(report.failed), len(report.sound), away

    return min(takes, key=rank)


def _fails(result: LineResult, limits: Limits) -> bool:
    counted: tuple[Difference, ...] = failing(result, limits)
    if any(difference.kind == "name" for difference in counted):
        return True
    return bool(counted) and result.error_rate > limits.max_error_rate


def _counts(difference: Difference, limits: Limits) -> bool:
    if difference.kind in NEVER_FAILS or difference.kind in limits.allowed:
        return False
    return difference.kind != "extra" or len(difference.heard.split()) > limits.max_extra_words


def _pace(lines: Sequence[ScriptLine], levels: Levels, limits: Limits) -> float | None:
    sound: tuple[int, int] | None = levels.sound(limits.silence_db)
    if sound is None:
        return None
    return sum(len(line.text.split()) for line in lines) * 60_000 / max(sound[1] - sound[0], 1)


def _sound_problems(levels: Levels, pace: float | None, word_count: int, limits: Limits) -> tuple[SoundProblem, ...]:
    sound: tuple[int, int] | None = levels.sound(limits.silence_db)
    if sound is None:
        return (SoundProblem("silent", 0, f"nothing is louder than {limits.silence_db:g} dB"),)
    first, last = sound
    found: list[SoundProblem] = []
    if first == 0:
        found.append(SoundProblem("clipped start", 0, "the voice is already going at the first moment"))
    if last >= levels.duration_ms:
        found.append(SoundProblem("clipped end", last, "the voice is still going at the last moment"))
    if first > limits.max_edge_silence_ms:
        found.append(SoundProblem("silence at the start", 0, f"{first / 1000:.1f} s"))
    if levels.duration_ms - last > limits.max_edge_silence_ms:
        found.append(SoundProblem("silence at the end", last, f"{(levels.duration_ms - last) / 1000:.1f} s"))
    for start, end in levels.silences(limits.silence_db, limits.max_pause_ms + 1):
        if first < start < last:
            found.append(SoundProblem("pause", start, f"{(end - start) / 1000:.1f} s of silence"))
    if levels.clipped_ms:
        detail: str = f"the sound is flattened at full scale in {len(levels.clipped_ms)} places"
        found.append(SoundProblem("clipping", levels.clipped_ms[0], detail))
    if pace is not None and word_count >= FEWEST_WORDS_FOR_PACE:
        if pace < limits.pace_wpm[0]:
            found.append(SoundProblem("slow", first, f"{pace:.0f} words a minute"))
        if pace > limits.pace_wpm[1]:
            found.append(SoundProblem("fast", first, f"{pace:.0f} words a minute"))
    return tuple(found)
