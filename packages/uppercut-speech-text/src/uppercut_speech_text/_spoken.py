"""Written text to the line a text-to-speech voice should read."""

from __future__ import annotations

import re
from typing import Any

from ._compare import BIG, CURRENCY, ONES, TENS
from ._glossary import Glossary

UNITS = {"GB": "gigabytes", "MB": "megabytes", "KB": "kilobytes", "TB": "terabytes", "GHz": "gigahertz", "MHz": "megahertz",
         "kHz": "kilohertz", "Hz": "hertz", "ms": "milliseconds", "fps": "frames per second", "km": "kilometers",
         "kg": "kilograms", "mph": "miles per hour", "dB": "decibels", "x": "times"}
ORDINALS = {"one": "first", "two": "second", "three": "third", "five": "fifth", "eight": "eighth", "nine": "ninth", "twelve": "twelfth"}
LETTERS = {"AI", "API", "CPU", "GPU", "UI", "UX", "OS", "IDE", "USB", "CLI", "URL", "IO", "FAQ", "PDF", "AWS", "QA", "IP", "ID",
           "AM", "PM", "EU", "UK", "USA", "CI", "CEO", "IPO", "SUV", "EV"}


def cardinal(n: int) -> str:
    if n < 20:
        return ONES[n]
    if n < 100:
        return TENS[n // 10 - 2] + (f"-{ONES[n % 10]}" if n % 10 else "")
    if n < 1000:
        return f"{ONES[n // 100]} hundred" + (f" {cardinal(n % 100)}" if n % 100 else "")
    word, size = next((w, s) for w, s in reversed(BIG.items()) if n >= s)
    return f"{cardinal(n // size)} {word}" + (f" {cardinal(n % size)}" if n % size else "")


def pairs(n: int) -> str:
    """1991 as nineteen ninety-one, 1080 as ten eighty."""
    high, low = divmod(n, 100)
    return f"{cardinal(high)} " + ("hundred" if low == 0 else f"oh {ONES[low]}" if low < 10 else cardinal(low))


def number(text: str) -> str:
    """Any digit form: 1,234 / 1991 / 5.4 / 1.2.3."""
    if "." in text:
        whole, *rest = text.replace(",", "").split(".")
        digits = lambda part: " ".join("oh" if d == "0" else ONES[int(d)] for d in part)
        return " point ".join([cardinal(int(whole)), *map(digits, rest)])
    n = int(text.replace(",", ""))
    year = "," not in text and len(text) == 4 and (1100 <= n <= 1999 or 2010 <= n <= 2099)
    if n >= 10 ** 15 or (len(text) > 1 and text[0] == "0"):
        return " ".join("oh" if d == "0" else ONES[int(d)] for d in text if d.isdigit())
    return pairs(n) if year else cardinal(n)


def ordinal(words: str) -> str:
    head, sep, last = re.split(r"([- ]?)(?=[a-z]+$)", words, maxsplit=1) if re.search(r"[- ]", words) else ("", "", words)
    return head + sep + ORDINALS.get(last, last[:-1] + "ieth" if last.endswith("y") else last + "th")


def money(m: re.Match[str]) -> str:
    unit, amount, scale = CURRENCY[m[1]], m[2], {"k": "thousand", "m": "million", "b": "billion"}.get((m[3] or "").lower(), m[3])
    if not scale and re.fullmatch(r"[\d,]+\.\d\d", amount) and unit != "yen":
        whole, cents = amount.split(".")
        return f"{number(whole)} {unit[:-1] if whole == '1' else unit}" + (f" and {cardinal(int(cents))} cents" if int(cents) else "")
    amount = amount.replace(",", "") if "." in amount else f"{int(amount.replace(',', '')):,}"
    return f"{number(amount)} {scale + ' ' if scale else ''}{unit[:-1] if amount == '1' and not scale and unit != 'yen' else unit}"


def acronym(m: re.Match[str]) -> str:
    word, plural = m[1], m[2] or ""
    return " ".join(word) + plural if word in LETTERS or not re.search("[AEIOUY]", word) else m[0]


NUM = r"\d[\d,]*(?:\.\d+)*"
RULES: list[tuple[str, Any]] = [
    (r"\[([^\]]+)\]\([^)]+\)", r"\1"),
    (r"`([^`]+)`", lambda m: re.sub(r"(?<=[a-z])(?=[A-Z])|_", " ", m[1]).lower() if re.search(r"[a-z][A-Z]|_", m[1]) else m[1]),
    (r"\*+|(?<!\w)_|_(?!\w)", ""),
    (r"(?<=\d)\s?[-\u2013]\s?(?=[\d$])", " to "),
    (r"\s*[\u2014\u2013]\s*|\s+--?\s+", ", "),
    (r"\u2026", "..."),
    (r"\bH\.?26([45])\b", lambda m: f"H two sixty-{ONES[int(m[1])]}"), (r"(?<=[A-Z\d])/(?=[A-Z\d])", " "), (r"-a-(?=[a-z])", " a "),
    (r"(?<=[A-Za-z])-(?=\d)", " "),
    (r"\bC\+\+", "C plus plus"), (r"\b([A-Z])#", r"\1 sharp"), (r"#(?=\d)", "number "),
    (r"([$€£¥])\s?(\d[\d,]*(?:\.\d+)?)(?:\s?(thousand|million|billion|trillion|[kKmMbB])\b)?-?", lambda m: money(m) + (" " if m[0].endswith("-") else "")),
    (r"(?<=\d)\s?%", " percent"), (r"\s*&\s*", " and "), (r"(?<=\w)\s?\+\s?(?=\w)", " plus "), (r"\s=\s", " equals "),
    (r"\b(\d+)\s?[x\u00d7]\s?(?=\d)|\b(1|4|9|16|21):(?=(?:1|3|9|16)\b)", lambda m: f"{m[1] or m[2]} by "),
    (r"\b(\d{1,2}):00\b(?=\s?[AaPp]\.?[Mm])", r"\1"), (r"\b(\d{1,2}):00\b", r"\1 o'clock"),
    (r"\b(\d{1,2}):(\d\d)\b", r"\1 \2"),
    (r"(\d)([AaPp][Mm])\b", lambda m: f"{m[1]} {m[2].upper()}"),
    (r"\b(\d{3,4})p(?=\d|\b)", lambda m: (pairs(int(m[1])) if int(m[1]) >= 1000 else f"{cardinal(int(m[1]) // 100)} {cardinal(int(m[1]) % 100)}") + " P"),
    (r"\b(\d[\d,.]*)\s?(" + "|".join(UNITS) + r")\b", lambda m: f"{m[1]} {UNITS[m[2]][:-1] if m[1] == '1' and m[2] in ('GB', 'MB', 'KB', 'TB') else UNITS[m[2]]}"),
    (r"\b(\d{1,2})K\b", lambda m: f"{m[1]} K" if int(m[1]) <= 16 else f"{m[1]} thousand"), (r"\b(\d{3})[kK]\b", r"\1 thousand"),
    (r"(\d)B\b", r"\1 billion"),
    (r"'?\b(\d\d(?:\d0)?|\d0)s\b", lambda m: "two thousands" if m[1] == "2000" else re.sub(r"y$", "ie", (pairs(int(m[1])) if len(m[1]) == 4 else cardinal(int(m[1])))) + "s"),
    (r"\b([\d,]+)(?:st|nd|rd|th)\b", lambda m: ordinal(cardinal(int(m[1].replace(",", ""))))),
    (r"(?<=[A-Za-z0-9])\.(?=[a-z]{2,}\b)|(?<!\S)\.(?=[a-z])", " dot "),
    (r"\b([A-Z]{2,5})(s)?(?=\d|\b)", acronym),
    (r"(?<=[A-Za-z])(?=\d)|(?<=\d)(?=[A-Za-z])", " "),
    (NUM, lambda m: number(m[0].rstrip(",")) + ("," if m[0].endswith(",") else "")),
    (r"\s+([,.!?;:])(?!\w)", r"\1"), (r",\s*(?=[,.!?;:])", ""), (r"\s{2,}", " "),
]


def spoken(written: str, glossary: Glossary | None = None) -> str:
    """The line a voice should read for a written one.

    >>> spoken("It raised $3.2 billion in 1991.")
    'It raised three point two billion dollars in nineteen ninety-one.'
    """
    kept, text = [], written
    terms = [t for t in (glossary or {}).get("terms", []) if t.get("spoken")]
    for term in sorted(terms, key=lambda t: -len(t["canonical"])):
        kept.append(term["spoken"])
        text = re.sub(r"(?<![A-Za-z0-9])" + re.escape(term["canonical"]) + r"(?![A-Za-z0-9])", chr(0xE000 + len(kept) - 1), text)
    for pattern, replacement in RULES:
        text = re.sub(pattern, replacement, text)
    return re.sub("[\ue000-\uf8ff]", lambda m: kept[ord(m[0]) - 0xE000], text).strip()
