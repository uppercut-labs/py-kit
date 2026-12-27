"""Lines up what was heard with what the script says, and names each difference."""

from __future__ import annotations

import difflib
import re
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from itertools import pairwise
from typing import Final, Literal, TypeAlias

from uppercut_speech_text import differences as differences_in_sound
from uppercut_transcript import Word

from .levels import SpeechCheckError
from .normal import Token, normalise

Kind: TypeAlias = Literal["missing", "changed", "name", "repeated", "extra", "contraction", "spelling"]
ALIKE: Final[float] = 0.8
JOINS: Final[tuple[tuple[int, int], ...]] = ((1, 2), (2, 1), (1, 3), (3, 1), (2, 3), (3, 2))
CONTRACTED: Final[Mapping[str, tuple[str, ...]]] = {
    "'s": ("is", "has", "us"),
    "'re": ("are",),
    "'ve": ("have",),
    "'ll": ("will", "shall"),
    "'d": ("would", "had"),
    "'m": ("am",),
    "n't": ("not",),
}
IRREGULAR_CONTRACTIONS: Final[Mapping[str, tuple[str, ...]]] = {
    "can't": ("can not", "cannot"),
    "won't": ("will not",),
    "gonna": ("going to",),
    "wanna": ("want to",),
    "gotta": ("got to",),
}
# Words nobody can hear apart. The recogniser chose the spelling, so none of these is a mistake of the voice.
SOUND_THE_SAME: Final[str] = """
2 to too|4 for fore|1 won|8 ate|c see sea|q queue cue|b be bee|r are|u you|y why|t tea|p pea|there their they're
its it's|your you're|whose who's|by buy bye|no know|new knew|right write rite|here hear|hole whole|week weak
wait weight|way weigh|disc disk|peace piece|break brake|plain plane|sight site cite|sent cent scent|role roll
threw through|wear where|weather whether|would wood|made maid|mail male|meet meat|not knot|our hour|pair pear
read red|sail sale|some sum|son sun|tail tale|allowed aloud|board bored|cell sell|check cheque|die dye
flour flower|grate great|higher hire|passed past|principal principle|root route|scene seen|steal steel
"""
SAME_SOUND_GROUPS: Final[tuple[frozenset[str], ...]] = tuple(
    frozenset(group.split()) for group in re.split(r"[|\n]", SOUND_THE_SAME.strip())
)


@dataclass(frozen=True)
class ScriptLine:
    """One line or sentence of the script. The identifier is what a report calls it by."""

    identifier: str
    text: str


@dataclass(frozen=True)
class Difference:
    """One place where the voice and the script part ways.

    `missing` was not said, `changed` is another word, `name` is a name that came out as something else, `repeated` was
    said twice, `extra` is not in the script, `contraction` is "it's" for "it is" or the other way round, and
    `spelling` is most likely the same word written differently.
    """

    kind: Kind
    expected: str
    heard: str
    start_ms: int
    end_ms: int


@dataclass(frozen=True)
class LineResult:
    """What was heard for one line."""

    line: ScriptLine
    heard: str
    start_ms: int | None
    end_ms: int | None
    differences: tuple[Difference, ...]
    word_errors: int
    word_count: int

    @property
    def error_rate(self) -> float:
        """Wrong, missing and extra words as a share of the words in the script. Spelling does not count."""
        return self.word_errors / self.word_count


@dataclass(frozen=True)
class _Step:
    """A stretch of script tokens and the stretch of heard tokens opposite it."""

    script: tuple[int, int]
    heard: tuple[int, int]
    kind: Kind | None


def compare(
    script: Sequence[ScriptLine],
    words: Sequence[Word],
    *,
    names: Collection[str] = (),
    same_as: Mapping[str, str] | None = None,
) -> tuple[LineResult, ...]:
    """Every script line with what was heard for it.

    Capitalised words inside a sentence count as names, and `names` adds others.
    """
    spoken: list[str] = [word for line in script for word in line.text.split()]
    owners: list[int] = [number for number, line in enumerate(script) for _ in line.text.split()]
    expected: tuple[Token, ...] = normalise(spoken, same_as)
    if not expected:
        raise SpeechCheckError("the script has no words")
    heard: tuple[Token, ...] = normalise([word.text for word in words], same_as)
    known_names: set[str] = _names(script) | {
        token.text for name in names for token in normalise(name.split(), same_as)
    }
    line_of: list[int] = [owners[token.first] for token in expected]
    said_words: list[str] = [word.text for word in words]

    def second_opinion(meant: slice, said: slice) -> set[str]:
        """The kinds of difference that uppercut-speech-text finds. It also knows units, ranges, ratios and titles."""
        found: Sequence[Mapping[str, object]] = differences_in_sound(
            _text(spoken, expected[meant]), _text(said_words, heard[said])
        )
        return {str(difference["kind"]) for difference in found}

    steps: list[_Step] = _align(
        [token.text for token in expected], [token.text for token in heard], known_names, line_of, second_opinion
    )

    differences: list[list[Difference]] = [[] for _ in script]
    errors: list[int] = [0] * len(script)
    heard_by: list[list[int]] = [[] for _ in script]
    for step in steps:
        # Words that are not in the script belong to the line that was being said.
        at: int = step.script[0] if step.script[0] < step.script[1] else step.script[0] - 1
        owner: int = line_of[max(at, 0)]
        heard_by[owner] += [n for token in heard[slice(*step.heard)] for n in range(token.first, token.last + 1)]
        if step.kind is None:
            continue
        start, end = _time_of(step, heard, words)
        said: str = _text(said_words, heard[slice(*step.heard)])
        meant: str = _text(spoken, expected[slice(*step.script)])
        differences[owner].append(Difference(step.kind, meant, said, start, end))
        if step.kind != "spelling":
            errors[owner] += max(step.script[1] - step.script[0], step.heard[1] - step.heard[0])

    results: list[LineResult] = []
    for number, line in enumerate(script):
        own: list[int] = sorted(set(heard_by[number]))
        results.append(
            LineResult(
                line,
                " ".join(words[n].text for n in own),
                words[own[0]].start_ms if own else None,
                words[own[-1]].end_ms if own else None,
                tuple(differences[number]),
                errors[number],
                sum(owners[token.first] == number for token in expected) or 1,
            )
        )
    return tuple(results)


def _names(script: Sequence[ScriptLine]) -> set[str]:
    """Words with a capital inside a sentence: "asked Kemeny", not "Asked"."""
    found: set[str] = set()
    for line in script:
        words: list[str] = line.text.split()
        for before, word in pairwise(words):
            bare: str = re.sub(r"[^\w]", "", re.sub(r"['’]s\b", "", word))
            if (
                bare[:1].isupper()
                and bare != "I"
                and not re.match(r"I['’]", word)
                and not re.search(r"[.?!:]\W*$", before)
            ):
                found |= {token.text for token in normalise([re.sub(r"['’]s\b", "", word)])}
    return {name for name in found if not name[0].isdigit()}


def _align(
    expected: Sequence[str],
    heard: Sequence[str],
    names: set[str],
    line_of: Sequence[int],
    second_opinion: Callable[[slice, slice], set[str]],
) -> list[_Step]:
    steps: list[_Step] = []
    matcher: difflib.SequenceMatcher[str] = difflib.SequenceMatcher(a=expected, b=heard, autojunk=False)
    for tag, a, b, c, d in matcher.get_opcodes():
        if tag == "equal":
            steps += [_Step((a + n, a + n + 1), (c + n, c + n + 1), None) for n in range(b - a)]
            continue
        found: list[_Step] = [_named(step, expected, heard, names) for step in _pair_up(expected, heard, (a, b), (c, d))]
        if any(step.kind not in (None, "spelling") for step in found) and len(set(line_of[a:b])) <= 1:
            # With a word on each side, because "GB" is only gigabytes after a number.
            kinds: set[str] = second_opinion(slice(max(a - 1, 0), b + 1), slice(max(c - 1, 0), d + 1))
            has_name: bool = any(step.kind == "name" for step in found)
            if "real" not in kinds and not (kinds and has_name):  # A name that came out as "would" is still wrong.
                found = [_Step((a, b), (c, d), "spelling" if kinds else None)]
        steps += found
    return _merged(steps, line_of)


def _named(step: _Step, expected: Sequence[str], heard: Sequence[str], names: set[str]) -> _Step:
    """The step with its final kind: a difference in a name is a wrong name, and extra words may be a repeat."""
    if step.kind in ("missing", "changed", "spelling"):
        opposite: str = " ".join(heard[slice(*step.heard)])
        for word in expected[slice(*step.script)]:
            if word in names and _bare(word).removesuffix("s") != _bare(opposite).removesuffix("s"):
                return _Step(step.script, step.heard, "name" if step.kind != "missing" else "missing")
    return step


def _merged(steps: Sequence[_Step], line_of: Sequence[int]) -> list[_Step]:
    """Neighbouring steps of the same kind as one, but never across two lines of the script."""
    done: list[_Step] = []
    for step in steps:
        last: _Step | None = done[-1] if done else None
        if (
            last is not None
            and step.kind == last.kind
            and step.kind in ("missing", "changed")
            and line_of[last.script[0]] == line_of[step.script[0]]
        ):
            done[-1] = _Step((last.script[0], step.script[1]), (last.heard[0], step.heard[1]), step.kind)
        else:
            done.append(step)
    return done


def _pair_up(
    expected: Sequence[str], heard: Sequence[str], script: tuple[int, int], spoken: tuple[int, int]
) -> list[_Step]:
    """The cheapest way to turn one stretch of the script into what was heard for it."""
    rows: int = script[1] - script[0]
    columns: int = spoken[1] - spoken[0]
    best: dict[tuple[int, int], tuple[float, tuple[int, int], Kind | None]] = {(0, 0): (0.0, (0, 0), None)}
    for row in range(rows + 1):
        for column in range(columns + 1):
            options: list[tuple[float, tuple[int, int], Kind | None]] = []
            for wide, tall in ((1, 1), (1, 0), (0, 1), *JOINS):
                before: tuple[int, int] = (row - wide, column - tall)
                if min(before) < 0:
                    continue
                meant: Sequence[str] = expected[script[0] + before[0] : script[0] + row]
                said: Sequence[str] = heard[spoken[0] + before[1] : spoken[0] + column]
                move: tuple[float, Kind | None] | None = _move(meant, said)
                if move is not None:
                    options.append((best[before][0] + move[0], before, move[1]))
            if options:
                best[row, column] = min(options, key=lambda option: option[0])
    steps: list[_Step] = []
    at: tuple[int, int] = (rows, columns)
    while at != (0, 0):
        _, before, kind = best[at]
        own: tuple[int, int] = (spoken[0] + before[1], spoken[0] + at[1])
        steps.append(_Step((script[0] + before[0], script[0] + at[0]), own, kind))
        at = before
    steps.reverse()
    return _with_repeats(steps, heard)


def _with_repeats(steps: Sequence[_Step], heard: Sequence[str]) -> list[_Step]:
    """Extra words next to each other as one run, called a repeat when that is what they are."""
    done: list[_Step] = []
    for step in steps:
        if step.kind == "extra" and done and done[-1].kind == "extra":
            step = _Step(step.script, (done.pop().heard[0], step.heard[1]), "extra")
        done.append(step)
    return [
        _Step(step.script, step.heard, "repeated") if step.kind == "extra" and _is_repeat(heard, step.heard) else step
        for step in done
    ]


def _move(meant: Sequence[str], said: Sequence[str]) -> tuple[float, Kind | None] | None:
    """What it costs to hear these words for those, and what the difference is called. None when it makes no sense."""
    if not said:
        return 1.0, "missing"
    if not meant:
        return 1.0, "extra"
    if _bare("".join(meant)) == _bare("".join(said)):
        return 0.0, None
    if _is_contraction(meant, said) or _is_contraction(said, meant):
        return 0.3, "contraction"
    if len(meant) > 1 or len(said) > 1:
        return None
    if any(meant[0] in group and said[0] in group for group in SAME_SOUND_GROUPS):
        return 0.2, "spelling"
    if meant[0][0].isdigit() or said[0][0].isdigit():
        return 1.5, "changed"
    alike: bool = difflib.SequenceMatcher(a=meant[0], b=said[0], autojunk=False).ratio() >= ALIKE
    return (0.5, "spelling") if alike else (1.5, "changed")


def _is_contraction(short: Sequence[str], long: Sequence[str]) -> bool:
    if len(short) != 1:
        return False
    whole: str = " ".join(long)
    if whole in IRREGULAR_CONTRACTIONS.get(short[0], ()):
        return True
    return any(
        short[0].endswith(ending) and whole == f"{short[0].removesuffix(ending)} {full}"
        for ending, fulls in CONTRACTED.items()
        for full in fulls
    )


def _is_repeat(heard: Sequence[str], run: tuple[int, int]) -> bool:
    """Whether these words were just said, or are a first try at the words right after them."""
    start, end = run
    count: int = end - start
    words: Sequence[str] = heard[start:end]
    if start >= count and list(heard[start - count : start]) == list(words):
        return True
    same: int = 0
    while same < count and end + same < len(heard) and heard[end + same] == words[same]:
        same += 1
    return same > 0 and same >= count - 1


def _time_of(step: _Step, heard: Sequence[Token], words: Sequence[Word]) -> tuple[int, int]:
    """When it was said. For missing words, the moment between the words around them."""
    if step.heard[1] > step.heard[0]:
        return words[heard[step.heard[0]].first].start_ms, words[heard[step.heard[1] - 1].last].end_ms
    at: int = step.heard[0]
    if at < len(heard):
        return words[heard[at].first].start_ms, words[heard[at].first].start_ms
    last: int = words[-1].end_ms if words else 0
    return last, last


def _text(words: Sequence[str], tokens: Sequence[Token]) -> str:
    return " ".join(words[tokens[0].first : tokens[-1].last + 1]) if tokens else ""


def _bare(text: str) -> str:
    return re.sub(r"[^\w]", "", text)
