"""What counts as private on screen: built-in private-network addresses and the caller's own expressions."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable, List, NamedTuple, Pattern, Sequence

_OCTET = r"(?:25[0-5]|2[0-4]\d|1?\d?\d)"


def _address(first: str) -> str:
    """An IPv4 address starting with the given octets, not part of a longer dotted number."""
    return rf"(?<![\d.]){first}(?![\d]|\.\d)"


PRIVATE_NETWORK = {
    # OCR confuses l, I, 1 and |, and o and 0
    "localhost": r"[l1i|]oca[l1i|]h[o0]st",
    "loopback address": "|".join([_address(rf"127(?:\.{_OCTET}){{3}}"), _address(r"0\.0\.0\.0"), r"\[::1\]"]),
    "private address": _address("(?:" + "|".join([
        rf"10(?:\.{_OCTET}){{3}}", rf"192\.168(?:\.{_OCTET}){{2}}", rf"172\.(?:1[6-9]|2\d|3[01])(?:\.{_OCTET}){{2}}",
        rf"169\.254(?:\.{_OCTET}){{2}}", rf"100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])(?:\.{_OCTET}){{2}}"]) + ")"),
    "tailnet name": r"\.ts\.?net(?![a-z])|\btail[0-9a-f]{4,}\b",
}


class Compiled(NamedTuple):
    name: str
    regex: Pattern
    tight: Pattern  # for text the engine read with its spaces gone


def compile_patterns(expressions: Iterable[str] = (), private_network: bool = True) -> List[Compiled]:
    """Raises ValueError naming a bad expression. All are case-insensitive."""
    listed = [(e, e) for e in expressions]
    named = [*PRIVATE_NETWORK.items(), *listed] if private_network else listed
    out = []
    for name, source in named:
        try:
            out.append(Compiled(name, re.compile(source, re.I),
                                re.compile(source.replace("\\ ", " ").replace(" ", ""), re.I)))
        except re.error as e:
            raise ValueError(f"bad regular expression {source!r}: {e}") from None
    return out


def load_patterns(path=None, private_network: bool = True) -> List[Compiled]:
    """One expression per line; blank lines and lines starting with "#" are skipped."""
    lines: Sequence[str] = []
    if path:
        lines = Path(path).read_text(encoding="utf-8-sig").splitlines()
    return compile_patterns((s.strip() for s in lines if s.strip() and not s.lstrip().startswith("#")),
                            private_network)


def normalise(text: str) -> str:
    """Undo the spacing and comma slips OCR makes inside addresses: "192. 168,1 .4" is 192.168.1.4."""
    text = re.sub(r"(?<=\d),(?=\d)", ".", text)
    return re.sub(r"\s*([.:/])\s*", r"\1", text)


def matches(lines, patterns: Sequence[Compiled]) -> List[dict]:
    """[{pattern, text, box}] for one frame's OCR lines; a phrase split over two boxes matches the joined text."""
    found: List[dict] = []
    everything = " ".join(line[0] for line in lines)
    for name, regex, tight in patterns:
        hits = [line for line in lines if regex.search(line[0]) or regex.search(normalise(line[0]))
                or tight.search(re.sub(r"\s+", "", line[0]))]
        found += [{"pattern": name, "text": line[0], "box": list(line[1])} for line in hits]
        if hits or not everything:
            continue
        joined = regex.search(everything) or regex.search(normalise(everything))
        if joined:
            box = [min(line[1][0] for line in lines), min(line[1][1] for line in lines),
                   max(line[1][2] for line in lines), max(line[1][3] for line in lines)]
            found.append({"pattern": name, "text": joined.group(0), "box": box})
    return found
