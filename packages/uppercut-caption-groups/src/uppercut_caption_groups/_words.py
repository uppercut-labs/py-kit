"""Word lists: joined tokens, phrase fixes, and spoken numbers written as numerals."""

import difflib
import logging
import re

log = logging.getLogger(__name__)

UNITS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
                                    "fifteen sixteen seventeen eighteen nineteen".split())}
TENS = {w: 10 * i for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
SCALES = {"hundred": 100, "thousand": 1000, "million": 10 ** 6, "billion": 10 ** 9}
ORDINALS = {"first": "1st", "second": "2nd", "third": "3rd", "fourth": "4th", "fifth": "5th", "sixth": "6th",
            "seventh": "7th", "eighth": "8th", "ninth": "9th", "tenth": "10th", "eleventh": "11th", "twelfth": "12th"}
DETERMINERS = {"the", "my", "your", "our", "his", "her", "their", "its"}  # "the first take", not "first, open it"
# What a recogniser splits off a word at its punctuation: ".com", "-in", "/or", ",000", "%". It writes no space in front of these.
SPLIT_OFF = re.compile(r"[.\-'’/@+&_:]\w|,\d|%")
# A word list without those spaces no longer says what belongs together, so only an address is joined there.
ADDRESS = re.compile(r"\.(com|org|net|io|dev|ai|app|edu|gov|co|tv|gg)\b", re.I)
APART = {"a", "an", "the", "your", "my", "our", "this", "that", "of", "in", "to", "and", "or"}  # "a .dev address"


class OptionsError(ValueError):
    """The options of a recording that cannot be used: an unknown key or value, or a fix that matches nothing."""


class Fixes(dict):
    """The fixes of one options file, with the file's name for the message."""

    def __init__(self, fixes, path):
        super().__init__(fixes)
        self.path = path


def core(text):
    return re.sub(r"[^\w$%.'\-]", "", text.lower().replace("’", "'")).strip(".-'")


def split_off(words, i, text="text"):
    """Whether token i belongs to the word before it. "-time" always does; for the rest the words have to keep the
    recogniser's leading spaces, or ".env" would join the word before it."""
    token = words[i][text]
    return bool(i and (re.match(r"\s*-[^\W\d]", token) or SPLIT_OFF.match(token) and any(w[text][:1].isspace() for w in words)))


def join_split(words, text="text", end="end"):
    """One word for each that the recogniser wrote as several tokens ("example" + ".com."), over the time of all of them."""
    out = []
    for i, w in enumerate(words):
        if split_off(words, i, text):
            out[-1] = {**out[-1], text: out[-1][text].rstrip() + w[text].strip(), end: w[end]}
        else:
            out.append(dict(w))
    return out


def join_addresses(words):
    out = []
    for w in words:
        if out and ADDRESS.match(w["text"]) and w["start"] - out[-1]["end"] < 0.3 and re.search(r"\w$", out[-1]["text"]) \
                and out[-1]["text"].lower() not in APART:
            out[-1] = {**out[-1], "text": out[-1]["text"] + w["text"], "end": w["end"]}
        else:
            out.append(w)
    return out


def join_split_tokens(words):
    out = []
    for w in words:
        if out and re.match(r"^([.,:]\d|-\w|['’]\w|%)", w["text"]) and w["start"] - out[-1]["end"] < 0.3:
            before = out[-1]["text"]
            if w["text"][0] == "." and core(before) in UNITS:  # "six" ".1"
                before = str(UNITS[core(before)])
            out[-1] = {**out[-1], "text": before + w["text"], "end": w["end"]}
        else:
            out.append(dict(w))
    return out


def tail(text):
    return re.search(r"[,.?!:;…]*[\"”')]*$", text).group(0)


def replace_run(words, i, n, text, **extra):
    """n words from i as one token, keeping the closing punctuation of the last."""
    return {**words[i], **extra, "text": text + tail(words[i + n - 1]["text"]), "end": words[i + n - 1]["end"]}


def apply_phrases(words, phrases, make):
    """Replace each phrase (longest first) with make(value) tokens' text."""
    table = sorted(((tuple(core(t) for t in k.split()), v) for k, v in phrases.items()), key=lambda kv: -len(kv[0]))
    keys, out, i = [core(w["text"]) for w in words], [], 0
    while i < len(words):
        for phrase, value in table:
            if phrase and tuple(keys[i:i + len(phrase)]) == phrase:
                out.append(make(words, i, len(phrase), value))
                i += len(phrase)
                break
        else:
            out.append(words[i])
            i += 1
    return out


def letters(text):
    return re.sub(r"[^\w$%']", "", text.lower().replace("’", "'"))


def spots(words, phrase):
    """[(first word, number of words)] where the phrase is said, however the recogniser split it into words."""
    want, keys, out = letters(phrase), [letters(w["text"]) for w in words], []
    for i in range(len(words)):
        said, n = keys[i], 1
        while said and len(said) < len(want) and i + n < len(words):
            said, n = said + keys[i + n], n + 1
        if want and keys[i] and said == want:
            while i + n < len(words) and re.fullmatch(r"[,.?!:;…]+", words[i + n]["text"]):  # a full stop that became a word of its own
                n += 1
            out.append((i, n))
    return out


def apply_fixes(words, fixes):
    """(words with each phrase replaced, the longest first, the fixes that matched)."""
    taken, used = {}, set()
    for phrase in sorted(fixes, key=lambda p: -len(letters(p))):
        for i, n in spots(words, phrase):
            used.add(phrase)
            if not any(i < a + m and a < i + n for a, (m, _) in taken.items()):
                taken[i] = (n, fixes[phrase])
    out, i = [], 0
    while i < len(words):
        n, text = taken.get(i, (1, None))
        out.append(words[i] if text is None else replace_run(words, i, n, text))
        i += n
    return out, used


def closest(words, phrase):
    """(likeness, text, start) of the words that look most like the phrase."""
    size, best = len(phrase.split()), (0.0, "", 0.0)
    for n in range(max(size - 1, 1), size + 2):
        for i in range(len(words) - n + 1):
            text = " ".join(w["text"] for w in words[i:i + n])
            best = max(best, (difflib.SequenceMatcher(None, letters(phrase), letters(text)).ratio(), text.strip(" ,.?!:;"), words[i]["start"]))
    return best


def require_matches(fixes, unused, spoken, shown):
    """Fail on a fix that matched nothing, with the closest words, unless the words already read as it wants."""
    for phrase in unused:
        if spots(shown, fixes[phrase]):
            log.warning("captions: the words already read \"%s\"; nothing says \"%s\"", fixes[phrase], phrase)
            continue
        _, near, at = max(closest(spoken, phrase), closest(shown, phrase))
        advice = f"; the closest are \"{near}\" at {at:.2f} s. Write those as the key" if near else ". Correct the key"
        raise OptionsError(f"the fix \"{phrase}\" in {getattr(fixes, 'path', 'the caption options')} matches nothing in the words"
                           f"{advice}, then run this again")


def small_number(token):
    """0-99 from one token: "seven", "forty", "twenty-one"; None otherwise."""
    if token in UNITS:
        return UNITS[token]
    if token in TENS:
        return TENS[token]
    a, _, b = token.partition("-")
    return TENS[a] + UNITS[b] if a in TENS and 0 < UNITS.get(b, 0) < 10 else None


def closes(word):
    return bool(tail(word["text"]))


def read_number(words, keys, i):
    """(value as text, words used) for a number spoken from i, or None. A comma or full stop ends the number."""
    n, total, part, used_scale = i, 0, None, False
    if keys[i] == "a" and i + 1 < len(keys) and keys[i + 1] in ("hundred", "thousand", "million", "billion"):
        part, n = 1, i + 1
    while n < len(keys):
        k = keys[n]
        value = small_number(k)
        if value is not None:
            if part is None:
                part = value
            elif part % 100 == 0 and used_scale and value < 100:
                part += value
            elif part in range(20, 100, 10) and 0 < value < 10:
                part += value
            elif 11 <= part <= 20 and 10 <= value < 100 and not used_scale and not total:   # a year: "twenty twenty six"
                if value % 10 == 0 and n + 1 < len(keys) and 0 < UNITS.get(keys[n + 1], 0) < 10 and not closes(words[n]):
                    value, n = value + UNITS[keys[n + 1]], n + 1
                return f"{part}{value:02d}", n + 1 - i
            else:
                break
        elif k in SCALES and part is not None:
            used_scale = True
            if k == "hundred":
                part *= 100
            else:
                total, part = total + part * SCALES[k], 0
        elif k == "and" and used_scale and n + 1 < len(keys) and small_number(keys[n + 1]) is not None and part is not None:
            n += 1
            continue
        else:
            break
        n += 1
        if closes(words[n - 1]):
            break
    if part is None or n == i:
        return None
    value, open_end = total + part, not closes(words[n - 1])
    if open_end and n + 1 < len(keys) and keys[n] == "point" and (keys[n + 1] in UNITS or keys[n + 1].isdigit()):
        digits, m = "", n + 1
        while m < len(keys) and (UNITS.get(keys[m], 10) < 10 or keys[m].isdigit()):
            digits += keys[m] if keys[m].isdigit() else str(UNITS[keys[m]])
            m += 1
            if closes(words[m - 1]):
                break
        return f"{value}.{digits}", m - i
    if open_end and keys[n:n + 3] == ["and", "a", "half"]:
        return f"{value}.5", n + 3 - i
    if value >= 10 ** 6:
        for name in ("billion", "million"):
            if value % (SCALES[name] // 10) == 0 and value >= SCALES[name]:
                return f"{value / SCALES[name]:g} {name}", n - i
    return f"{value:,}", n - i


def numerals(words):
    keys, out, i = [core(w["text"]) for w in words], [], 0
    while i < len(words):
        k, before = keys[i], keys[i - 1] if i else ""
        digits = re.fullmatch(r"\$?[\d,]*\.?\d+", k)
        found = (words[i]["text"].strip("\"“(").rstrip(",.?!:;"), 1) if digits else read_number(words, keys, i)
        if found:
            text, n = found
            unit = keys[i + n] if i + n < len(keys) and not closes(words[i + n - 1]) else ""
            alone = text == "1" and n == 1 and k == "one"
            if unit in ("dollar", "dollars", "bucks") and not text.startswith("$"):
                text, n = "$" + text, n + 1
                rest = i + n + (i + n < len(keys) and keys[i + n] == "and")
                cents = None
                if rest < len(keys) and "." not in text and not closes(words[i + n - 1]):
                    cents = (int(keys[rest]), 1) if keys[rest].isdigit() else read_number(words, keys, rest)
                if cents and rest + cents[1] < len(keys) and keys[rest + cents[1]] in ("cent", "cents"):
                    text, n = f"{text}.{int(cents[0]):02d}", rest + cents[1] + 1 - i
                alone = False
            elif unit in ("percent", "%"):
                text, n, alone = text + "%", n + 1, False
            elif unit in ("x", "×"):
                text, n, alone = text + "×", n + 1, False
            if not alone:
                out.append(replace_run(words, i, n, text) if (n > 1 or not digits) else words[i])
                i += n
                continue
        elif k in ORDINALS and (k not in ("first", "second") or before in DETERMINERS):
            out.append(replace_run(words, i, 1, ORDINALS[k]))
            i += 1
            continue
        elif "-" in k:
            parts = k.split("-")
            if any(small_number(p) is not None for p in parts) and (set(parts) - {"one"} & set(UNITS) or parts == ["one", "to", "one"]
                                                                    or any(p in TENS for p in parts)):
                out.append(replace_run(words, i, 1, "-".join(str(small_number(p)) if small_number(p) is not None else p for p in parts)))
                i += 1
                continue
        out.append(words[i])
        i += 1
    return out


def normalise(words, fixes=None, icons=None, numbers=True):
    """The words as the captions show them. A fix matches the words as spoken, or as they read once numbers are set."""
    words, fixes = join_split_tokens(join_addresses(words)), fixes or {}
    words, used = apply_fixes(words, fixes)
    spoken, words = words, join_split_tokens(words)  # a fix can leave a piece of the word before it: "percent" fixed to "%"
    if icons:
        words = apply_phrases(words, icons, lambda ws, i, n, v: replace_run(
            ws, i, n, " ".join(w["text"].strip(",.?!") for w in ws[i:i + n]), icons=list(v)))
    if numbers:
        words = numerals(words)
    if icons:  # "3 H" said as "three h" matches once the number is a numeral
        words = apply_phrases(words, icons, lambda ws, i, n, v: ws[i] if ws[i].get("icons") else replace_run(
            ws, i, n, " ".join(w["text"].strip(",.?!") for w in ws[i:i + n]), icons=list(v)))
    words, late = apply_fixes(words, {k: v for k, v in fixes.items() if k not in used})
    require_matches(fixes, [k for k in fixes if k not in used | late], spoken, words)
    return join_split_tokens(words)
