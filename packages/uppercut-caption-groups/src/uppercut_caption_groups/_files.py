"""Word files in, subtitle files out, and words placed on a cut."""

import json
import unicodedata

from ._words import Fixes, OptionsError, join_split

KEYS = ("fixes", "keep", "icons", "numbers")


def load_words(path, edl=None):
    """The words of a word list or a transcript, split words joined, placed on the cut when an edl is given."""
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    transcript = isinstance(data, dict) and "segments" in data
    if isinstance(data, dict):
        spoken = [w for s in data.get("segments") or [] for w in s.get("words") or []]
        data = spoken if spoken or transcript and "words" not in data else data["words"]
    words = [{"text": str(w[2]), "start": float(w[0]), "end": float(w[1])} if isinstance(w, (list, tuple)) else
             {**w, "text": str(w.get("text", w.get("word", ""))), "start": float(w["start"]), "end": float(w["end"])}
             for w in data]
    words = [w for w in words if w["text"].strip()]
    if transcript or any(w["text"][0].isspace() for w in words):  # a list without the spaces is joined by its pauses, in normalise()
        words = join_split(words)
    words = [{**w, "text": w["text"].strip()} for w in words]
    return retime(words, edl) if edl else words


def retime(words, edl):
    """Source-clock words placed on the cut. A word stays when half of it, or 0.15 s, is inside a kept range."""
    if isinstance(edl, str):
        with open(edl, encoding="utf-8") as f:
            edl = json.load(f)
    fps = edl.get("fps") if isinstance(edl, dict) else None
    keep = edl["keep"] if isinstance(edl, dict) else edl
    snap = (lambda t: round(t * fps) / fps) if fps else (lambda t: t)
    out, at = [], 0.0
    for k in keep:
        if isinstance(k, dict) and "gap" in k:
            at += snap(k["gap"])
            continue
        lo, hi = (k["in"], k["out"]) if isinstance(k, dict) else (k[0], k[1])
        for w in words:
            inside = min(w["end"], hi) - max(w["start"], lo)
            if inside > 0 and inside >= min(0.15, (w["end"] - w["start"]) / 2) - 1e-6:
                out.append({**w, "start": round(max(w["start"], lo) - lo + at, 3), "end": round(min(w["end"], hi) - lo + at, 3)})
        at += snap(hi) - snap(lo)
    return out


def direction(text):
    """rtl when the first letter with a direction is Hebrew, Arabic, Persian or Urdu; else ltr."""
    for ch in text:
        kind = unicodedata.bidirectional(ch)
        if kind in ("R", "AL"):
            return "rtl"
        if kind == "L":
            return "ltr"
    return "ltr"


def stamp(t, comma):
    ms = round(t * 1000)
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d}{',' if comma else '.'}{ms % 1000:03d}"


def rows(caption, max_chars=42):
    """A subtitle file's text: one row, or the two most even rows when it is longer than max_chars."""
    texts = [w["text"] for w in caption["words"]]
    if len(caption["text"]) <= max_chars or len(texts) < 2:
        return caption["text"]
    cut = min(range(1, len(texts)), key=lambda i: abs(len(" ".join(texts[:i])) - len(" ".join(texts[i:]))))
    return " ".join(texts[:cut]) + "\n" + " ".join(texts[cut:])


def srt(lines, max_chars=42):
    return "\n".join(f"{i}\n{stamp(c['start'], True)} --> {stamp(c['end'], True)}\n{rows(c, max_chars)}\n" for i, c in enumerate(lines, 1))


def vtt(lines, max_chars=42):
    return "WEBVTT\n\n" + "\n".join(f"{stamp(c['start'], False)} --> {stamp(c['end'], False)}\n{rows(c, max_chars)}\n" for c in lines)


def load_options(path):
    """The options of one recording, ready to pass to group(): numbers comes back as True (numerals) or False."""
    if not path:
        return {}
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    unknown = set(data) - set(KEYS)
    if unknown:
        raise OptionsError(f"{path} has {', '.join(sorted(unknown))}; the keys are {', '.join(sorted(KEYS))}")
    if data.get("numbers", "numerals") not in ("numerals", "spoken"):
        raise OptionsError(f"\"numbers\" in {path} is {data['numbers']!r}; write numerals or spoken")
    if "numbers" in data:
        data["numbers"] = data["numbers"] == "numerals"
    if data.get("fixes"):
        data["fixes"] = Fixes(data["fixes"], path)
    return data
