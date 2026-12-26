"""Word lists: joined tokens, phrase fixes, and spoken numbers written as numerals."""

import re

UNITS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
                                    "fifteen sixteen seventeen eighteen nineteen".split())}
TENS = {w: 10 * i for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
SCALES = {"hundred": 100, "thousand": 1000, "million": 10 ** 6, "billion": 10 ** 9}
ORDINALS = {"first": "1st", "second": "2nd", "third": "3rd", "fourth": "4th", "fifth": "5th", "sixth": "6th",
            "seventh": "7th", "eighth": "8th", "ninth": "9th", "tenth": "10th", "eleventh": "11th", "twelfth": "12th"}
DETERMINERS = {"the", "my", "your", "our", "his", "her", "their", "its"}  # "the first take", not "first, open it"


def core(text):
    return re.sub(r"[^\w$%.'\-]", "", text.lower().replace("’", "'")).strip(".-'")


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
    words = join_split_tokens(words)
    if fixes:
        words = apply_phrases(words, fixes, lambda ws, i, n, v: replace_run(ws, i, n, v))
    if icons:
        words = apply_phrases(words, icons, lambda ws, i, n, v: replace_run(
            ws, i, n, " ".join(w["text"].strip(",.?!") for w in ws[i:i + n]), icons=list(v)))
    if numbers:
        words = numerals(words)
    if icons:  # "3 H" said as "three h" matches once the number is a numeral
        words = apply_phrases(words, icons, lambda ws, i, n, v: ws[i] if ws[i].get("icons") else replace_run(
            ws, i, n, " ".join(w["text"].strip(",.?!") for w in ws[i:i + n]), icons=list(v)))
    return words
