"""Caption lines from words: what stays together, where lines break, and how long each is up."""

import re

from ._words import closes, core, normalise

WEAK_ENDS = {"a", "an", "the", "of", "to", "and", "or", "in", "on", "for", "with", "my", "your", "is", "at", "by", "from"}


def is_name(text):
    return bool(re.match(r"[\"“(]?[A-Z][\w'’.&-]*[a-z0-9]?", text)) and core(text) not in ("i", "i'm", "i'll", "i've", "i'd")


def atoms(words, keep, max_words):
    """Runs of words that stay on one line."""
    phrases = sorted((tuple(core(t) for t in p.split()) for p in keep or []), key=len, reverse=True)
    keys, out, i, sentence_start = [core(w["text"]) for w in words], [], 0, True
    while i < len(words):
        n = next((len(p) for p in phrases if p and tuple(keys[i:i + len(p)]) == p), 1)
        if n == 1:
            named = is_name(words[i]["text"])
            while i + n < len(words) and n < min(3, max_words) and named and not closes(words[i + n - 1]):
                nxt = words[i + n]["text"]
                if re.match(r"^[\d.]+[.,?!]*$", nxt):
                    n += 1
                    break
                if sentence_start and n == 1 or not is_name(nxt):
                    break
                n += 1
        out.append(words[i:i + n])
        sentence_start = bool(re.search(r"[.?!][\"”')]*$", words[i + n - 1]["text"]))
        i += n
    return out


def line_text(line):
    return " ".join(w["text"] for w in line)


def split_phrase(pieces, fits, max_words, min_hold):
    """The fewest lines that fit, then the most even, avoiding lines that end on a weak word or go by too fast."""
    best = {0: ((0, 0.0), [])}
    for j in range(1, len(pieces) + 1):
        options = []
        for i in range(j):
            line = [w for p in pieces[i:j] for w in p]
            text = line_text(line)
            if i < j - 1 and (len(line) > max_words or not fits(text)):
                continue
            (lines, cost), kept = best[i]
            until = pieces[j][0]["start"] if j < len(pieces) else line[-1]["end"] + min_hold
            cost += len(text) ** 2 + (400 if j < len(pieces) and core(line[-1]["text"]) in WEAK_ENDS else 0)
            cost += 2000 if until - line[0]["start"] < min_hold else 0
            options.append(((lines + 1, cost), kept + [line]))
        best[j] = min(options, key=lambda o: o[0])
    return best[len(pieces)][1]


def group(words, max_chars=42, max_words=7, max_gap=0.6, *, keep=None, fixes=None, icons=None, numbers=True,
          min_hold=1.0, hang=0.4, measure=None, max_width=None):
    """[{"start", "end", "text", "words"}]. measure(text) with max_width fits by drawn width instead of characters."""
    fits = (lambda t: measure(t) <= max_width) if measure else (lambda t: len(t) <= max_chars)
    words = normalise(words, fixes, icons, numbers)
    phrases, phrase = [], []
    for piece in atoms(words, keep, max_words):
        if phrase and (piece[0]["start"] - phrase[-1][-1]["end"] > max_gap or re.search(r"[.?!…][\"”')]*$", phrase[-1][-1]["text"])):
            phrases.append(phrase)
            phrase = []
        phrase.append(piece)
    lines = [line for p in phrases + ([phrase] if phrase else []) for line in split_phrase(p, fits, max_words, min_hold)]

    def fits_two_rows(line):
        return fits(line_text(line)) or any(fits(line_text(line[:i])) and fits(line_text(line[i:])) for i in range(1, len(line)))

    def room(k):
        return (lines[k + 1][0]["start"] if k + 1 < len(lines) else float("inf")) - lines[k][0]["start"]

    k = 0
    while k < len(lines):  # a line the speech runs past joins the neighbour it fits with
        if room(k) < min_hold:
            near = [j for j in (k + 1, k - 1) if 0 <= j < len(lines) and fits_two_rows(lines[min(j, k)] + lines[max(j, k)])]
            if near:
                j = min(near, key=lambda j: lines[max(j, k)][0]["start"] - lines[min(j, k)][-1]["end"])
                a, b = min(j, k), max(j, k)
                lines[a:b + 1] = [lines[a] + lines[b]]
                k = max(a - 1, 0)
                continue
        k += 1
    out = []
    for k, line in enumerate(lines):
        start = line[0]["start"]
        end = max(line[-1]["end"] + hang, start + min_hold)
        out.append({"start": round(start, 3), "end": round(min(end, start + room(k)), 3), "text": line_text(line), "words": line})
    return out
