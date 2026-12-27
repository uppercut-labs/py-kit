"""One spelling for what a script and a recogniser write differently but a voice says the same way.

`$1,024`, `one thousand twenty four dollars` and `1024 dollars` all become `1024 dollars`; `nineteen ninety-one` becomes
`1991`; `C#` becomes `c sharp`; `G T E` becomes `gte`.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

ONES: Final[tuple[str, ...]] = (
    *("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"),
    *("ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"),
)
TENS: Final[tuple[str, ...]] = ("twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")
SMALL: Final[dict[str, int]] = {name: value for value, name in enumerate(ONES)} | {
    name: 10 * value for value, name in enumerate(TENS, 2)
}
SCALES: Final[Mapping[str, int]] = {"thousand": 10**3, "million": 10**6, "billion": 10**9, "trillion": 10**12}
IRREGULAR_ORDINALS: Final[dict[str, int]] = {
    "first": 1,
    "second": 2,
    "third": 3,
    "fifth": 5,
    "eighth": 8,
    "ninth": 9,
    "twelfth": 12,
}
ORDINALS: Final[dict[str, int]] = (
    {f"{name}th": value for name, value in SMALL.items() if value < 20}
    | {f"{name[:-1]}ieth": value for name, value in SMALL.items() if value >= 20}
    | IRREGULAR_ORDINALS
)
DECADES: Final[Mapping[str, int]] = {f"{name[:-1]}ies": value for name, value in SMALL.items() if value >= 20}

MARK_AT_END: Final[re.Pattern[str]] = re.compile(r"[,;:.?!]\W*$")
INITIALS: Final[re.Pattern[str]] = re.compile(r"\b(?:[a-z]\.){2,}")
CURRENCIES: Final[Mapping[str, str]] = {"$": "dollars", "€": "euros", "£": "pounds"}
SYMBOLS: Final[tuple[tuple[re.Pattern[str], str], ...]] = (
    (re.compile(r"(?<=\d),(?=\d{3})"), ""),
    (re.compile(r"(?<=\d):(?=\d\d)"), ""),
    (re.compile(r"(?<=[a-z])\+\+"), " plus plus "),
    (re.compile(r"(?<=[a-z])#"), " sharp "),
    (re.compile(r"#(?=\d)"), " number "),
    (re.compile(r"(?<![\w.])\.(?=[a-z])|(?<=[a-z])\.(?=[a-z])"), " dot "),
    (re.compile(r"%"), " percent "),
    (re.compile(r"&"), " and "),
    (re.compile(r"\+"), " plus "),
    (re.compile(r"="), " equals "),
    (re.compile(r"([$€£])"), r" \1 "),
    (re.compile(r"(?<=\d)(?!(?:st|nd|rd|th|s|k)\b)(?=[a-z])|(?<=[a-z])(?=\d)"), " "),
)
SAME: Final[Mapping[str, str]] = {
    "okay": "ok",
    "all right": "alright",
    "versus": "vs",
    "per cent": "percent",
    "dollar": "dollars",
    "euro": "euros",
    "pound": "pounds",
    "cent": "cents",
    "till": "until",
}


@dataclass(frozen=True)
class Token:
    """A word in its one spelling, and the words of the text it came from: `first` up to and including `last`."""

    text: str
    first: int
    last: int


def normalise(words: Sequence[str], same_as: Mapping[str, str] | None = None) -> tuple[Token, ...]:
    """The tokens of a text that is already split into words.

    `same_as` maps a phrase to the phrase it should count as, such as `{"cube and tease": "Kubernetes"}`.
    """
    pieces: list[Token] = [
        Token(piece, number, number) for number, word in enumerate(words) for piece in _spell_out(word)
    ]
    phrases: list[tuple[list[str], list[str]]] = [
        (_spell_out_all(said), _spell_out_all(meant)) for said, meant in {**SAME, **(same_as or {})}.items()
    ]
    phrases.sort(key=lambda phrase: -len(phrase[0]))
    tokens: list[Token] = []
    run: list[Token] = []
    for piece in _replace(pieces, phrases):  # Numbers are read between marks: "three, twenty" is not 320.
        if run and run[-1].last != piece.first and MARK_AT_END.search(words[run[-1].last]):
            tokens += _read_numbers(run)
            run = []
        run.append(piece)
    return tuple(_join_letters([*tokens, *_read_numbers(run)]))


def _spell_out(word: str) -> list[str]:
    plain: str = "".join(c for c in unicodedata.normalize("NFKD", word) if not unicodedata.combining(c))
    text: str = plain.lower().replace("’", "'").replace("‘", "'")
    text = INITIALS.sub(lambda found: found[0].replace(".", ""), text)
    for pattern, meaning in SYMBOLS:
        text = pattern.sub(meaning, text)
    text = re.sub(r"[^\w.'$€£ ]|_", " ", text)
    pieces: list[str] = [piece.strip(".'") for piece in text.split()]
    return [_number_with_ending(piece) for piece in pieces if piece]


def _number_with_ending(piece: str) -> str:
    """`one's` as `1's`, the way a recogniser writes it."""
    number: str = piece.removesuffix("'s")
    return f"{SMALL[number]}'s" if number != piece and number in SMALL else piece


def _spell_out_all(phrase: str) -> list[str]:
    return [piece for word in phrase.split() for piece in _spell_out(word)]


def _replace(pieces: Sequence[Token], phrases: Sequence[tuple[list[str], list[str]]]) -> list[Token]:
    done: list[Token] = []
    at: int = 0
    while at < len(pieces):
        for said, meant in phrases:
            if said and [piece.text for piece in pieces[at : at + len(said)]] == said:
                first, last = pieces[at].first, pieces[at + len(said) - 1].last
                done += [Token(text, first, last) for text in meant]
                at += len(said)
                break
        else:
            done.append(pieces[at])
            at += 1
    return done


def _join_letters(tokens: Sequence[Token]) -> list[Token]:
    """`g t e` as `gte`. The words "a" and "i" stay on their own."""
    done: list[Token] = []
    run: list[Token] = []
    for token in [*tokens, Token("", 0, 0)]:
        if len(token.text) == 1 and token.text.isalpha() and token.text not in "ai":
            run.append(token)
            continue
        if run:
            done.append(Token("".join(letter.text for letter in run), run[0].first, run[-1].last))
            run = []
        if token.text:
            done.append(token)
    return done


def _read_numbers(pieces: Sequence[Token]) -> list[Token]:
    texts: list[str] = [piece.text for piece in pieces]
    done: list[Token] = []
    at: int = 0
    while at < len(pieces):
        currency: str | None = CURRENCIES.get(texts[at])
        start: int = at + 1 if currency else at
        found: tuple[str, int] | None = _number_at(texts, start)
        if found is None:
            if currency is None:
                done.append(pieces[at])
            at += 1
            continue
        value, end = found
        if currency is None and texts[end : end + 1] == ["dollars"]:
            value, end = _with_cents(texts, value, end)
            currency = "dollars" if texts[end - 1] == "cents" else None
        first, last = pieces[at].first, pieces[end - 1].last
        done.append(Token(value, first, last))
        if currency is not None:
            done.append(Token(currency, first, last))
        at = end
    return done


def _with_cents(texts: Sequence[str], dollars: str, at: int) -> tuple[str, int]:
    """`3 dollars and 63 cents` as `3.63`. Without cents, only the number itself is read."""
    after: int = at + 2 if texts[at + 1 : at + 2] == ["and"] else at + 1
    cents: tuple[str, int] | None = _number_at(texts, after)
    if cents is None or not (dollars + cents[0]).isdigit() or texts[cents[1] : cents[1] + 1] != ["cents"]:
        return dollars, at
    return f"{dollars}.{int(cents[0]):02d}", cents[1] + 1


def _number_at(texts: Sequence[str], at: int) -> tuple[str, int] | None:
    """The number that starts here, in digits, and where it ends."""
    text: str = texts[at] if at < len(texts) else ""
    if re.fullmatch(r"\d+k", text):
        return str(int(text[:-1]) * 1000), at + 1
    ending: re.Match[str] | None = re.fullmatch(r"(\d+)(?:(st|nd|rd|th)|s)", text)
    if ending is not None:
        return ending[1] + ("th" if ending[2] else "s"), at + 1
    if re.fullmatch(r"\d+\.\d+", text):
        scale: int | None = SCALES.get(texts[at + 1]) if at + 1 < len(texts) else None
        whole, part = text.split(".")
        if scale is not None and len(part) <= 3:
            return str(int(whole + part) * scale // 10 ** len(part)), at + 2
        return text, at + 1
    counted: tuple[int, int, str] | None = _count(texts, at)
    if counted is None:
        return None
    value, end, suffix = counted
    if suffix:
        return f"{value}{suffix}", end
    if texts[end : end + 1] == ["point"]:
        digits: str = ""
        after: int = end + 1
        while after < len(texts) and (digit := _digit(texts[after])) is not None:
            digits += digit
            after += 1
        if digits and texts[after : after + 1] and texts[after] in SCALES and len(digits) <= 3:
            return str(int(f"{value}{digits}") * SCALES[texts[after]] // 10 ** len(digits)), after + 1
        if digits:
            return f"{value}.{digits}", after
    if texts[end : end + 1] == ["k"] and value < 1000:
        return str(value * 1000), end + 1
    return str(value), end


def _count(texts: Sequence[str], at: int) -> tuple[int, int, str] | None:
    """A whole number: its value, where it ends, and `th` or `s` when it is an ordinal or a decade."""
    total: int = 0
    smallest_scale: int = 10**15
    end: int = at
    while True:
        joined: bool = end > at and texts[end : end + 1] == ["and"]
        group: tuple[int, int, str] | None = _below_thousand(texts, end + 1 if joined else end, opens=end == at)
        if group is None:
            break
        value, after, suffix = group
        scale: int = SCALES.get(texts[after], 1) if after < len(texts) and not suffix else 1
        if end > at and (scale >= smallest_scale or value >= 1000):
            break
        total += value * scale
        end = after + (1 if scale > 1 else 0)
        if suffix or scale == 1:
            return total, end, suffix
        smallest_scale = scale
    return None if end == at else (total, end, "")


def _below_thousand(texts: Sequence[str], at: int, *, opens: bool) -> tuple[int, int, str] | None:
    """`three hundred and five`, `nineteen ninety one` or plain digits."""
    word: str = texts[at] if at < len(texts) else ""
    after: str = texts[at + 1] if at + 1 < len(texts) else ""
    if word.isdigit():
        return int(word), at + 1, ""
    if word in ("a", "an") and opens and (after == "hundred" or after in SCALES):
        value, end, suffix = 1, at + 1, ""
    else:
        small: tuple[int, int, str] | None = _below_hundred(texts, at)
        if small is None:
            return None
        value, end, suffix = small
    if suffix:
        return value, end, suffix
    if texts[end : end + 1] == ["hundred"] and value > 0:
        rest_at: int = end + 2 if texts[end + 1 : end + 2] == ["and"] else end + 1
        rest: tuple[int, int, str] | None = _below_hundred(texts, rest_at)
        if rest is not None and texts[rest[1] : rest[1] + 1] != ["hundred"]:
            return value * 100 + rest[0], rest[1], rest[2]
        return value * 100, end + 1, ""
    if opens and value > 0 and texts[end : end + 1] in (["oh"], ["o"]) and value >= 10:
        unit: str | None = _digit(texts[end + 1]) if end + 1 < len(texts) else None
        if unit is not None:
            return value * 100 + int(unit), end + 2, ""
    if opens and value > 0:  # Years and prices are said in pairs: "twenty twenty four", "four thirty".
        pair: tuple[int, int, str] | None = _below_hundred(texts, end)
        if pair is not None and pair[0] >= 10 and texts[pair[1] : pair[1] + 1] != ["hundred"]:
            return value * 100 + pair[0], pair[1], pair[2]
    return value, end, ""


def _below_hundred(texts: Sequence[str], at: int) -> tuple[int, int, str] | None:
    word: str = texts[at] if at < len(texts) else ""
    if word in ORDINALS:
        return ORDINALS[word], at + 1, "th"
    if word in DECADES:
        return DECADES[word], at + 1, "s"
    if word not in SMALL:
        return None
    value: int = SMALL[word]
    after: str = texts[at + 1] if at + 1 < len(texts) else ""
    if value >= 20 and 0 < SMALL.get(after, 0) < 10:
        return value + SMALL[after], at + 2, ""
    if value >= 20 and 0 < ORDINALS.get(after, 0) < 10 and after != "second":  # "a twenty second clip"
        return value + ORDINALS[after], at + 2, "th"
    return value, at + 1, ""


def _digit(text: str) -> str | None:
    if text in ("oh", "o"):
        return "0"
    if text.isdigit():
        return text
    return str(SMALL[text]) if SMALL.get(text, 10) < 10 else None
