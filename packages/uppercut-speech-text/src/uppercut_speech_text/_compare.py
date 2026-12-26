"""Compare a script with what a recogniser heard, by the words that differ."""

from __future__ import annotations

import difflib
import re
import unicodedata
from decimal import Decimal
from typing import TypedDict

from ._glossary import Glossary


class Difference(TypedDict):
    kind: str
    expected: str
    heard: str
    at: int


ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
        "eighteen nineteen").split()
TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
SMALL = {**{w: i for i, w in enumerate(ONES)}, **{w: 20 + 10 * i for i, w in enumerate(TENS)}}
BIG = {"thousand": 10 ** 3, "million": 10 ** 6, "billion": 10 ** 9, "trillion": 10 ** 12}
ORDINAL = {**{w + "th": i for w, i in SMALL.items() if not w.endswith("y")}, **{w[:-1] + "ieth": n for w, n in SMALL.items() if w in TENS},
           "first": 1, "second": 2, "third": 3, "fifth": 5, "eighth": 8, "ninth": 9, "twelfth": 12}
DECADE = {"tens": 10, **{w[:-1] + "ies": n for w, n in SMALL.items() if w in TENS}}
CURRENCY = {"$": "dollars", "€": "euros", "£": "pounds", "¥": "yen"}
UNITS = {"gb": "gigabytes", "mb": "megabytes", "kb": "kilobytes", "tb": "terabytes", "ghz": "gigahertz", "mhz": "megahertz",
         "khz": "kilohertz", "hz": "hertz", "ms": "milliseconds", "fps": "frames per second", "km": "kilometers",
         "kg": "kilograms", "mph": "miles per hour", "db": "decibels", "x": "times"}
SYMBOLS = {"%": " percent ", "&": " and ", "=": " equals ", "@": " at ", "°": " degrees ", "+": " plus "}
HOMOPHONES = """there their they're|to too two 2|for four fore 4|one won 1|ate eight 8|your you're|whose who's|write right|
by buy bye|new knew|know no|hear here|wear where|weather whether|which witch|through threw|peace piece|brake break|
site sight cite|sync sink|cache cash|queue cue|bass base|role roll|see sea|week weak|weight wait|wood would|whole hole|
some sum|sun son|night knight|mail male|made maid|meet meat|affect effect|principal principle|scene seen|great grate|
plane plain|read red|board bored|pair pear|tail tale|ok okay|vs versus|mr mister|dr doctor|gray grey|
center centre|theater theatre|gb gigabyte"""
SOUND = {w: group.split()[0] for group in HOMOPHONES.replace("\n", "").split("|") for w in group.split()}


def _number(tokens: list[str], i: int) -> tuple[str, int] | None:
    """(text, next index) of the number starting at tokens[i], or None. Words and digits follow one grammar, so
    "nineteen ninety one", "one thousand nine hundred ninety one" and "1991" all give "1991"."""
    n = len(tokens)

    def value(k: int) -> int | None:
        if k >= n:
            return None
        t = tokens[k]
        return SMALL[t] if t in SMALL else int(t) if t.isdigit() else None

    def cardinal(k: int) -> tuple[int, int]:
        total, cur, by_word, scale = 0, None, False, 10 ** 15
        while k < n:
            t, v = tokens[k], value(k)
            if v is not None:
                if cur is None:
                    cur, by_word = v, t in TENS
                elif cur >= 100 and cur % 100 == 0 and v < 100:
                    cur, by_word = cur + v, t in TENS
                elif by_word and 0 < v < 10 and t in SMALL:
                    cur, by_word = cur + v, False
                else:
                    break
            elif t == "hundred" and (cur is None or 0 < cur < 100):
                cur, by_word = (cur or 1) * 100, False
            elif t in BIG and BIG[t] < scale and (cur or total == 0):
                scale = BIG[t]
                total, cur, by_word = total + (cur or 1) * scale, None, False
            elif t == "and" and (total or (cur and cur % 100 == 0)) and value(k + 1) is not None:
                more, after = cardinal(k + 1)
                if more >= 100:
                    break
                return total + (cur or 0) + more, after
            else:
                break
            k += 1
        return total + (cur or 0), k

    if re.fullmatch(r"\d+(\.\d+)+", tokens[i]):
        text, k = tokens[i], i + 1
    elif value(i) is not None or tokens[i] in BIG or tokens[i] == "hundred":
        whole, k = cardinal(i)
        plain = all(value(j) is not None for j in range(i, k))
        if plain and 10 <= whole <= 99:                                    # years are read in pairs
            if k + 1 < n and tokens[k] in ("oh", "o") and 0 < (value(k + 1) or 0) < 10:
                whole, k = whole * 100 + value(k + 1), k + 2
            elif 10 <= (value(k) or 0) <= 99:
                low, after = cardinal(k)
                if low <= 99:
                    whole, k = whole * 100 + low, after
            elif k < n and tokens[k] in DECADE:
                return f"{whole * 100 + DECADE[tokens[k]]}s", k + 1
            elif k < n and tokens[k] == "hundreds":
                return f"{whole * 100}s", k + 1
        text = str(whole)
        if k < n and tokens[k] == "thousands" and plain and whole < 100:
            return f"{whole * 1000}s", k + 1
        room = 100 if whole % 100 == 0 else 10 if whole % 10 == 0 and whole >= 20 else 0
        if k < n and whole and 0 < ORDINAL.get(tokens[k], 100) < room:
            return f"{whole + ORDINAL[tokens[k]]}th", k + 1
        if k < n and tokens[k] in ("hundredth", "thousandth") and whole:
            return f"{whole * (100 if tokens[k] == 'hundredth' else 1000)}th", k + 1
        while k + 1 < n and tokens[k] == "point" and (tokens[k + 1] in ("oh", "o") or value(k + 1) is not None):
            k, text = k + 1, text + "."
            while k < n and (tokens[k] in ("oh", "o") or value(k) is not None):
                text += "0" if tokens[k] in ("oh", "o") else str(value(k))
                k += 1
    else:
        return None
    while k < n and tokens[k] in BIG and text.count(".") < 2:
        text, k = f"{Decimal(text) * BIG[tokens[k]]:f}", k + 1
        text = text.rstrip("0").rstrip(".") if "." in text else text
    return text, k


def normalise(text: str) -> list[str]:
    """The words of a text as they sound: lower case, no punctuation, every number as digits.

    >>> normalise("It cost $3.2 billion in nineteen ninety-one.")
    ['it', 'cost', '3200000000', 'dollars', 'in', '1991']
    """
    t = unicodedata.normalize("NFKD", text.replace("\u2019", "'").replace("\u2018", "'"))
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = re.sub(r"(?<=[a-z])(?=[A-Z][a-z])", " ", t)                                     # BuildDeck, but NeXT stays whole
    t = re.sub(r"(?<=\d)B\b", " billion", re.sub(r"([$€£¥]\s?[\d.,]*\d)M\b", r"\1 million", t)).lower()
    t = re.sub(r"(\d)\s+\.(\d)", r"\1.\2", t)                                           # a recogniser splits 2.0 as "2 .0"
    t = re.sub(r"(?<=\d),(?=\d{3}\b)", "", t)
    t = re.sub(r"([$€£])\s?(\d+)\.(\d\d)\b(?!\s*(?:thousand|million|billion|trillion))",
               lambda m: f"{m[2]} {CURRENCY[m[1]]} {int(m[3])} cents", t)
    t = re.sub(r"([$€£¥])\s?(\d[\d.]*\d|\d)\s*(thousand|million|billion|trillion|k)?\b",
               lambda m: f"{m[2]} {(m[3] or '').replace('k', 'thousand') if m[3] == 'k' else m[3] or ''} {CURRENCY[m[1]]} ", t)
    t = re.sub(r"#\s?(?=\d)", " number ", t.replace("c++", "c plus plus")).replace("#", " sharp ")
    t = re.sub(r"\b(\d+)\s?[x\u00d7]\s?(?=\d)|\b(1|4|9|16|21):(?=(?:1|3|9|16)\b)", lambda m: f"{m[1] or m[2]} by ", t)
    t = re.sub(r"(?<=\d):00\b|\bo'clock\b", " ", t)
    t = re.sub(r"(?<=\d)\s?[-\u2013]\s?(?=\d)", " to ", t)                                 # 10-20 is said "ten to twenty"
    for symbol, word in SYMBOLS.items():
        t = t.replace(symbol, word)
    t = re.sub(r"\b([a-z])\.(?=[a-z]\b)", r"\1", t)                                     # p.m. is one word
    t = re.sub(r"(?<=[a-z0-9])\.(?=[a-z])", " dot ", t)                                 # program.vb
    t = re.sub(r"(\d)(?:st|nd|rd|th)\b", r"\1 ORD", t)
    t = re.sub(r"\b(\d+)s\b", r"\1 ERA", t)
    t = re.sub(r"\b(\d+)\s?(" + "|".join(UNITS) + r")\b", lambda m: f"{m[1]} {UNITS[m[2]]}", t)
    t = re.sub(r"(?<=[a-z])(?=\d)|(?<=\d)(?=[a-z])", " ", t)                            # vb6, 1080p
    t = re.sub(r"\b0(\d)\b", r"oh \1", re.sub(r"(\d):(\d)", r"\1 \2", t))
    words = [w.strip("'") for w in re.sub(r"[^a-zA-Z0-9.' ]+|\.(?!\d)|(?<!\d)\.", " ", t).split()]
    words = [w for w in words if w]
    out, i = [], 0
    while i < len(words):
        w = words[i]
        after = words[i + 1] if i + 1 < len(words) else ""
        if w == "a" and (after in BIG or after == "hundred"):
            i += 1
            continue
        found = _number(words, i)
        if found:
            number, i = found
            if words[i:i + 1] in (["ORD"], ["ERA"]):
                number, i = number + {"ORD": "th", "ERA": "s"}[words[i]], i + 1
            if out[-2:-1] and out[-1] == "and" and out[-2] in CURRENCY.values() and words[i:i + 1] == ["cents"]:
                out.pop()
            out.append(number)
            if words[i:i + 1] == ["x"]:
                out, i = out + ["times"], i + 1
            continue
        out.append(f"{ORDINAL[w]}th" if w in ORDINAL else f"{DECADE[w]}s" if w in DECADE else w)
        i += 1
    return out


def _sound(word: str) -> str:
    """One key for words that sound the same or are spelled two ways."""
    if word in SOUND:
        return SOUND[word]
    word = re.sub(r"'s$", "s", word)
    word = {"whos": "whose", "youre": "your"}.get(word, word)
    word = re.sub(r"is(e|ed|es|ing|ation)$", r"iz\1", word) if len(word) > 5 else word
    word = re.sub(r"(?<=[a-z]{2})our(s|ed|ing|ful|ite|ites)?$", r"or\1", word) if len(word) > 4 else word
    if word in {u.split()[0] for u in UNITS.values()} | set(CURRENCY.values()) | {"cents"} and word.endswith("s"):
        word = word[:-1]
    return SOUND.get(word, word)


def _aliased(words: list[str], glossary: Glossary | None) -> list[tuple[str, str]]:
    """[(key, words as written)]: a glossary term counts as one word, whichever listed form was said."""
    forms: dict[tuple[str, ...], str] = {}
    for term in (glossary or {}).get("terms", []):
        key = "".join(normalise(term["canonical"]))
        for form in [term["canonical"], term.get("spoken"), *term.get("variants", [])]:
            if form and normalise(form):
                forms[tuple(normalise(form))] = key
    longest, i = max(map(len, forms), default=0), 0
    out: list[tuple[str, str]] = []
    while i < len(words):
        for size in range(min(longest, len(words) - i), 0, -1):
            if tuple(words[i:i + size]) in forms:
                out.append((forms[tuple(words[i:i + size])], " ".join(words[i:i + size])))
                i += size
                break
        else:
            out.append((_sound(words[i]), words[i]))
            i += 1
    return out


def _same(a: list[tuple[str, str]], b: list[tuple[str, str]]) -> bool:
    """One side joins or splits the other's words: Q A and QA, 2 64 and 264, 200 K and 200000."""
    joined = lambda pairs, k: re.sub(r"^(\d+)k$", r"\g<1>000", "".join(p[k] for p in pairs).replace(" ", ""))
    return any(joined(a, k) == joined(b, k) for k in (0, 1))


def differences(expected: str, heard: str, glossary: Glossary | None = None) -> list[Difference]:
    """Every place the two texts differ after normalising, in the order of `expected`.

    `kind` is "real" for another, a missing or an extra word, and "spelling" for the same sound written another way:
    a homophone, joined or split words, British and American spelling, or a variant from the glossary. `at` is the
    index of the first differing word in `normalise(expected)`, counting a glossary term as one word.
    """
    a, b = _aliased(normalise(expected), glossary), _aliased(normalise(heard), glossary)
    said = lambda pairs: " ".join(words for _, words in pairs)
    found: list[Difference] = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(a=[k for k, _ in a], b=[k for k, _ in b], autojunk=False).get_opcodes():
        if op == "equal":
            found += [{"kind": "spelling", "expected": x[1], "heard": y[1], "at": i}
                      for i, x, y in zip(range(i1, i2), a[i1:i2], b[j1:j2]) if x[1] != y[1]]
        else:
            found.append({"kind": "spelling" if _same(a[i1:i2], b[j1:j2]) else "real", "expected": said(a[i1:i2]), "heard": said(b[j1:j2]), "at": i1})
    return found
