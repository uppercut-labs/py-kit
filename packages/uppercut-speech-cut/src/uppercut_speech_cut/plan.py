"""Decides what to cut out of a talk, and puts every cut in a silence."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction
from typing import Final, Literal, TypeAlias

from uppercut_speech_check import Levels
from uppercut_transcript import Word

from .cut import Cut, Piece, SpeechCutError, nearest_words

Reason: TypeAlias = Literal["silence at the start", "silence at the end", "pause", "filler", "retake", "marked"]
Span: TypeAlias = tuple[int, int]
"""A stretch of the recording, from start to end in milliseconds."""

SHORTEST_SILENCE_MS: Final[int] = 80
"""Shorter ones are inside words, such as the closed lips in "apple"."""
CLEAR_PHRASE: Final[int] = 4
"""A retake phrase with fewer words, such as "take two", only counts when it is a sentence of its own."""
SENTENCE_GAP_MS: Final[int] = 1000
RETAKE_WINDOW_MS: Final[int] = 20_000
RESTART_WINDOW_MS: Final[int] = 12_000
SAME_OPENING: Final[int] = 3
SCRAP_MS: Final[int] = 250
SORRY: Final[frozenset[str]] = frozenset({"sorry", "oops", "wait", "no", "okay", "ok", "actually", "um", "uh"})


@dataclass(frozen=True)
class CutRules:
    """What goes, and how much silence stays."""

    max_pause_ms: int | None = 700
    """A longer pause is shortened. None leaves pauses alone."""
    keep_pause_ms: int = 300
    """What stays of it, half on each side. The same goes for the silence around everything else that is cut out."""
    lead_ms: int | None = 200
    """Silence kept before the first word. None leaves the start alone."""
    tail_ms: int | None = 500
    """Silence kept after the last word. None leaves the end alone."""
    fillers: frozenset[str] = frozenset({"um", "uh", "uhm", "erm", "hmm"})
    retake_phrases: tuple[str, ...] = (
        "let me start that again",
        "let me start again",
        "let me start over",
        "let me try that again",
        "let me redo that",
        "let me say that again",
        "scratch that",
        "cut that",
        "take two",
    )
    """Said after a mistake. The phrase goes, with the sentence it takes back."""
    restarts: Literal["cut", "suggest", "ignore"] = "suggest"
    """What to do when a sentence starts again with the same three words and nothing was said about it."""
    silence_db: float = -45.0
    """Anything quieter is silence."""

    def __post_init__(self) -> None:
        if self.keep_pause_ms < 0 or (self.max_pause_ms is not None and self.max_pause_ms < self.keep_pause_ms):
            raise SpeechCutError("keep_pause_ms must be 0 or more, and max_pause_ms at least as long")


DEFAULT_RULES: Final[CutRules] = CutRules()


@dataclass(frozen=True)
class Removal:
    """A stretch of the recording that goes, or could go."""

    start_ms: int
    end_ms: int
    reason: Reason
    text: str = ""


@dataclass(frozen=True)
class Plan:
    """A cut, and why it looks the way it does."""

    cut: Cut
    words: tuple[Word, ...]
    """The words that are left, at their time in the result."""
    removed: tuple[Removal, ...]
    suggested: tuple[Removal, ...]
    """Restarts to look at, and fillers that run into the words around them. None of this was cut."""
    hard_cuts_ms: tuple[int, ...]
    """Where in the recording a cut had to go through sound, because there is no silence between two words."""


@dataclass(frozen=True)
class _Edge:
    """A place to cut between two words. It is hard when there is sound."""

    ms: int
    is_hard: bool


@dataclass(frozen=True)
class _Talk:
    """The recording, as the steps below look at it."""

    words: Sequence[Word]
    levels: Levels
    quiet: tuple[Span, ...]
    rules: CutRules

    def middle(self, index: int) -> int:
        """The middle of a word: the one moment of it that its times can be trusted on."""
        return (self.words[index].start_ms + self.words[index].end_ms) // 2

    def silence_between(self, start_ms: int, end_ms: int) -> Span | None:
        """The silence that takes up most of the time between two moments. It may reach past them."""
        shared: list[tuple[int, Span]] = [
            (min(last, end_ms) - max(first, start_ms), (first, last)) for first, last in self.quiet
        ]
        longest: tuple[int, Span] = max(shared, default=(0, (0, 0)), key=lambda entry: entry[0])
        return longest[1] if longest[0] > 0 else None

    def edge_after(self, index: int) -> _Edge:
        """Where to stop after a word: half the pause that stays, into the silence behind it."""
        end: int = self.middle(index + 1) if index + 1 < len(self.words) else self.levels.duration_ms
        silence: Span | None = self.silence_between(self.middle(index), end)
        if silence is None:
            return self.quietest(self.middle(index), end)
        first, last = silence
        return _Edge(min(first + self.rules.keep_pause_ms // 2, (first + last) // 2), is_hard=False)

    def edge_before(self, index: int) -> _Edge:
        """Where to start before a word: half the pause that stays, ahead of its first sound."""
        start: int = self.middle(index - 1) if index > 0 else 0
        silence: Span | None = self.silence_between(start, self.middle(index))
        if silence is None:
            return self.quietest(start, self.middle(index))
        first, last = silence
        return _Edge(max(last - self.rules.keep_pause_ms // 2, (first + last) // 2), is_hard=False)

    def quietest(self, start_ms: int, end_ms: int) -> _Edge:
        """The quietest step between two words that run into each other."""
        steps: range = range(start_ms, max(end_ms, start_ms + 1), 10)
        return _Edge(min(steps, key=lambda ms: self.levels.loudest(ms, ms + 1)), is_hard=True)


def plan_cut(
    words: Sequence[Word],
    levels: Levels,
    fps: Fraction,
    rules: CutRules = DEFAULT_RULES,
    *,
    source: str = "talk",
    remove: Sequence[Span] = (),
    protect: Sequence[Span] = (),
    select: Sequence[Span] | None = None,
) -> Plan:
    """The cut of one recording.

    `remove` marks parts that go and `protect` parts that nothing touches. `select` keeps only these parts, in the order
    they are given. A part is taken by its words, the ones whose middle is inside it, and cut in the silence next to
    them. A part without words is cut at its own times.
    """
    for start, end in [*remove, *protect, *(select or ())]:
        if not 0 <= start < end:
            raise SpeechCutError(f"{start}-{end} ms is not a part of the recording")
    quiet: tuple[Span, ...] = levels.silences(rules.silence_db, SHORTEST_SILENCE_MS)
    if not quiet:
        raise SpeechCutError(
            f"nothing in the recording is quieter than {rules.silence_db:g} dB, so there is no silence to cut in. "
            f"Its quietest moment is {min(levels.db):.0f} dB"
        )
    talk: _Talk = _Talk(words, levels, quiet, rules)
    gone, restarts = _mistakes(words, rules)
    removals: list[Removal] = []
    suggested: list[Removal] = []
    hard: set[int] = set()
    lost: set[int] = set()

    marked: list[tuple[int, int, Reason]] = []
    for span in remove:
        run: range = _words_in(talk, span)
        if run:
            marked.append((run.start, run.stop, "marked"))
        else:
            removals.append(Removal(*span, "marked"))
    for first, after, reason in _joined([*gone, *marked]):
        before: _Edge = talk.edge_after(first - 1) if first > 0 else _Edge(0, is_hard=False)
        behind: _Edge = talk.edge_before(after) if after < len(words) else _Edge(levels.duration_ms, is_hard=False)
        removal: Removal = Removal(before.ms, max(before.ms, behind.ms), reason, _said(words[first:after]))
        if reason == "filler" and (before.is_hard or behind.is_hard):
            suggested.append(removal)
            continue
        removals.append(removal)
        lost |= set(range(first, after))
        hard |= {edge.ms for edge in (before, behind) if edge.is_hard}
    suggested += [
        Removal(words[a].start_ms, words[b].start_ms, "retake", _said(words[a:b]))
        for a, b in restarts
        if a not in lost and b not in lost
    ]
    lost = {index for index in lost if not any(start <= talk.middle(index) < end for start, end in protect)}

    removals += _silences(talk, [index for index in range(len(words)) if index not in lost])
    removals = [part for removal in removals for part in _outside(removal, protect)]
    kept: list[Span] = _what_is_left(removals, levels.duration_ms)
    if select is not None:
        chosen: list[Span] = []
        picked: set[int] = set()
        for span in select:
            run = _words_in(talk, span)
            edges: tuple[_Edge, _Edge] = (_Edge(span[0], is_hard=False), _Edge(span[1], is_hard=False))
            if run:
                edges = (talk.edge_before(run.start), talk.edge_after(run.stop - 1))
            hard |= {edge.ms for edge in edges if edge.is_hard}
            chosen.append((edges[0].ms, edges[1].ms))
            picked |= set(run)
        kept = _selected(kept, chosen)
        lost |= set(range(len(words))) - picked

    left: list[int] = [index for index in range(len(words)) if index not in lost]
    pieces: list[Piece] = _on_frames(
        [span for span in kept if _is_wanted(talk, span, left, protect)], levels, fps, source
    )
    if not pieces:
        raise SpeechCutError("nothing is left after the cut")
    cut: Cut = Cut(fps, tuple(pieces))
    return Plan(
        cut,
        nearest_words(cut, [words[index] for index in left], source),
        _merged(removals),
        tuple(sorted(suggested, key=lambda removal: removal.start_ms)),
        tuple(sorted(hard)),
    )


def _mistakes(words: Sequence[Word], rules: CutRules) -> tuple[list[tuple[int, int, Reason]], list[tuple[int, int]]]:
    """Runs of words that go, and restarts that are only suggested."""
    keys: list[str] = [re.sub(r"[^\w]", "", word.text).casefold() for word in words]
    openings: list[int] = [
        index
        for index, word in enumerate(words)
        if index == 0
        or re.search(r"[.!?]\W*$", words[index - 1].text)
        or word.start_ms - words[index - 1].end_ms > SENTENCE_GAP_MS
    ]
    gone: list[tuple[int, int, Reason]] = [(n, n + 1, "filler") for n, key in enumerate(keys) if key in rules.fillers]
    gone += [(first, after, "retake") for first, after in _announced(words, keys, openings, rules.retake_phrases)]
    restarts: list[tuple[int, int]] = []
    for number, opening in enumerate(openings):
        for again in openings[number + 1 :]:
            if words[again].start_ms - words[opening].start_ms > RESTART_WINDOW_MS:
                break
            same: list[str] = keys[again : again + SAME_OPENING]
            if again - opening >= SAME_OPENING == len(same) and keys[opening : opening + SAME_OPENING] == same:
                restarts.append((opening, again))
                break
    if rules.restarts == "cut":
        return gone + [(first, after, "retake") for first, after in restarts], []
    return gone, restarts if rules.restarts == "suggest" else []


def _announced(
    words: Sequence[Word], keys: Sequence[str], openings: Sequence[int], phrases: Sequence[str]
) -> list[tuple[int, int]]:
    """Sentences that the speaker took back out loud, each up to the word after "let me start that again"."""
    found: list[tuple[int, int]] = []
    said: list[list[str]] = sorted(
        ([re.sub(r"[^\w]", "", part).casefold() for part in p.split()] for p in phrases), key=len
    )
    at: int = 0
    while at < len(keys):
        phrase: list[str] | None = next((p for p in reversed(said) if p and list(keys[at : at + len(p)]) == p), None)
        if phrase is None:
            at += 1
            continue
        after: int = at + len(phrase)
        start: int = at
        while start > 0 and keys[start - 1] in SORRY:
            start -= 1
        if len(phrase) < CLEAR_PHRASE and not (start in openings and (after in openings or after == len(keys))):
            at += 1
            continue
        near: list[int] = [
            n for n in openings if n < start and words[start].start_ms - words[n].start_ms < RETAKE_WINDOW_MS
        ]
        same: list[int] = [
            n for n in near if list(keys[n : n + 2]) == list(keys[after : after + 2]) and after + 1 < len(keys)
        ]
        found.append(((same or near or [start])[-1], after))
        at = after
    return found


def _joined(runs: Sequence[tuple[int, int, Reason]]) -> list[tuple[int, int, Reason]]:
    """Runs of words that touch or overlap, as one. What was marked or taken back says more than a filler."""
    order: tuple[Reason, ...] = ("marked", "retake", "filler")
    done: list[tuple[int, int, Reason]] = []
    for first, after, reason in sorted(runs):
        if done and first <= done[-1][1]:
            start, end, before = done.pop()
            done.append((start, max(end, after), min(reason, before, key=order.index)))
        else:
            done.append((first, after, reason))
    return done


def _silences(talk: _Talk, left: Sequence[int]) -> list[Removal]:
    """The silence at both ends and in long pauses, around the words that are left."""
    rules: CutRules = talk.rules
    sound: Span | None = talk.levels.sound(rules.silence_db)
    if sound is None:
        raise SpeechCutError(f"nothing in the recording is louder than {rules.silence_db:g} dB")
    first, last = sound
    if left:
        opening: Span | None = talk.silence_between(0, talk.middle(left[0]))
        closing: Span | None = talk.silence_between(talk.middle(left[-1]), talk.levels.duration_ms)
        first = 0 if opening is None else opening[1]
        last = talk.levels.duration_ms if closing is None else closing[0]
    found: list[Removal] = []
    if rules.lead_ms is not None and first > rules.lead_ms:
        found.append(Removal(0, first - rules.lead_ms, "silence at the start"))
    if rules.tail_ms is not None and last + rules.tail_ms < talk.levels.duration_ms:
        found.append(Removal(last + rules.tail_ms, talk.levels.duration_ms, "silence at the end"))
    for start, end in talk.quiet:
        if rules.max_pause_ms is not None and end - start > rules.max_pause_ms and start >= first and end <= last:
            half: int = rules.keep_pause_ms // 2
            found.append(Removal(start + half, end - half, "pause"))
    return found


def _outside(removal: Removal, protect: Sequence[Span]) -> list[Removal]:
    """What may go of a removal when nothing inside the protected parts may."""
    spans: list[Span] = [(removal.start_ms, removal.end_ms)]
    for first, last in protect:
        spans = [
            (start, end) for a, b in spans for start, end in ((a, min(b, first)), (max(a, last), b)) if start < end
        ]
    return [Removal(start, end, removal.reason, removal.text) for start, end in spans]


def _what_is_left(removals: Sequence[Removal], duration_ms: int) -> list[Span]:
    kept: list[Span] = []
    now: int = 0
    for removal in sorted(removals, key=lambda removal: removal.start_ms):
        if removal.start_ms > now:
            kept.append((now, removal.start_ms))
        now = max(now, removal.end_ms)
    return [*kept, (now, duration_ms)] if now < duration_ms else kept


def _selected(kept: Sequence[Span], chosen: Sequence[Span]) -> list[Span]:
    """The chosen parts in their order, without what is cut out of them, and without playing an overlap twice."""
    found: list[Span] = []
    before: Span = (0, 0)
    for start, end in chosen:
        first: int = before[1] if before[0] <= start < before[1] else start
        found += [(max(a, first), min(b, end)) for a, b in kept if max(a, first) < min(b, end)]
        before = (start, end)
    return found


def _is_wanted(talk: _Talk, span: Span, left: Sequence[int], protect: Sequence[Span]) -> bool:
    """False for a scrap between two cuts: too short to be anything, and no word that stays is in it."""
    start, end = span
    if end - start >= SCRAP_MS or any(first < end and start < last for first, last in protect):
        return True
    if talk.words:
        return any(start <= talk.middle(index) < end for index in left)
    return talk.levels.loudest(start, end) >= talk.rules.silence_db


def _on_frames(spans: Sequence[Span], levels: Levels, fps: Fraction, source: str) -> list[Piece]:
    """Spans as whole frames, never less than the span."""
    total: int = max(1, levels.duration_ms * fps // 1000)
    pieces: list[Piece] = []
    for start_ms, end_ms in spans:
        start: int = min(start_ms * fps // 1000, total - 1)
        end: int = min(max(-(-(end_ms * fps) // 1000), start + 1), total)
        if pieces and pieces[-1].start <= start <= pieces[-1].end:
            pieces[-1] = Piece(source, pieces[-1].start, max(pieces[-1].end, end))
        else:
            pieces.append(Piece(source, start, end))
    return pieces


def _merged(removals: Sequence[Removal]) -> tuple[Removal, ...]:
    """Removals in order, the ones that overlap as one."""
    done: list[Removal] = []
    for removal in sorted(removals, key=lambda removal: (removal.start_ms, removal.end_ms)):
        if done and removal.start_ms <= done[-1].end_ms:
            last: Removal = done.pop()
            main: Removal = last if last.text or not removal.text else removal
            text: str = " ".join(part for part in (last.text, removal.text) if part)
            removal = Removal(last.start_ms, max(last.end_ms, removal.end_ms), main.reason, text)
        if removal.start_ms < removal.end_ms:
            done.append(removal)
    return tuple(done)


def _words_in(talk: _Talk, span: Span) -> range:
    inside: list[int] = [index for index in range(len(talk.words)) if span[0] <= talk.middle(index) < span[1]]
    return range(inside[0], inside[-1] + 1) if inside else range(0)


def _said(words: Sequence[Word]) -> str:
    return " ".join(word.text for word in words)
