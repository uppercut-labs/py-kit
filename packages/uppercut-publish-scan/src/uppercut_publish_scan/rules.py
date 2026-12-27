"""What to look for: the private word list, the values of an env file, and the presets."""

from __future__ import annotations

import fnmatch
import re
import urllib.parse
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

MIN_VALUE_LENGTH: Final[int] = 12
"""An env file value shorter than this is too likely to be an ordinary word (`production`, `localhost`)."""

SHORT_IN_BINARY: Final[int] = 5
"""Compressed data holds any four letters by chance, so shorter text is only looked for in readable runs."""


class RulesError(Exception):
    """The rules cannot be used. The message never holds a private word or value."""


@dataclass(frozen=True)
class Rule:
    """One thing to look for."""

    name: str
    detail: str
    pattern: re.Pattern[str]
    anchors: tuple[str, ...] = ()
    """Lower-case text, one of which every match holds. Empty when that is not known, and the pattern always runs."""
    is_stand_in: Callable[[re.Match[str]], bool] | None = None
    """True for a match that names nobody, such as `/home/user`."""
    message_only: bool = False
    noisy: bool = False
    """Short enough to turn up in compressed data by chance; see `content.Text`."""
    private: bool = False
    """The matched text must not be printed, not even as part of a file name."""


# Tokens

PLACEHOLDER: Final[str] = (
    r"\$?\$\{[^{}@]+\}"  # ${NAME}, and $${NAME} where one $ escapes the other
    r"|\$\([^()@]+\)"
    r"|\{\{[^{}@]+\}\}"
    r"|\{[\w.()\[\],!:-]*\}"
    r"|<[^<>@]+>"
    r"|\$\d"
    # A bare $name has no end mark, so only one in capitals or one that says what it holds counts: $Real9word is a password.
    r"|\$?\$(?-i:[A-Z_][A-Z0-9_]*|[A-Za-z_]*(?:[Pp]ass|[Pp]w|[Ss]ecret|[Tt]oken|[Kk]ey|[Cc]red)[A-Za-z_]*)"
)
"""What marks the place of a password, to its end: a real one may start with $, { or < as well."""

STAND_IN_CREDENTIAL: Final[re.Pattern[str]] = re.compile(
    rf"://[^\s:/@]+:(?:pw|pass|password|secret|x+|\*+|%s|(?:{PLACEHOLDER})+)@"
    r"|@(?:host|hostname|localhost|127\.0\.0\.1|(?:[^\s/@]*\.)?(?:example|invalid|test|localhost)|(?:[^\s/@]*\.)?example\.(?:com|org|net))"
    r"(?=[\s/:?'\"`),\]]|$)",
    re.IGNORECASE,
)


def _names_no_real_login(match: re.Match[str]) -> bool:
    return STAND_IN_CREDENTIAL.search(match.group(0)) is not None


def _token(name: str, detail: str, pattern: str, *anchors: str) -> Rule:
    return Rule(name, detail, re.compile(pattern), anchors)


SECRETS: Final[tuple[Rule, ...]] = (
    _token("private-key", "a private key", r"-----BEGIN [A-Z0-9 ]{0,40}PRIVATE KEY(?: BLOCK)?-----", "private key"),
    _token(
        "github-token",
        "a GitHub token",
        r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})",
        "ghp_",
        "gho_",
        "ghu_",
        "ghs_",
        "ghr_",
        "github_pat_",
    ),
    _token("npm-token", "an npm token", r"\bnpm_[A-Za-z0-9]{30,}", "npm_"),
    _token("pypi-token", "a PyPI token", r"\bpypi-[A-Za-z0-9_-]{40,}", "pypi-"),
    _token("model-key", "an API key that starts with sk-", r"\bsk-(?=[A-Za-z0-9_-]*\d)[A-Za-z0-9_-]{20,}", "sk-"),
    _token("google-key", "a Google API key", r"\bAIza[0-9A-Za-z_-]{30,}", "aiza"),
    _token("aws-key", "an AWS access key id", r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b", "akia", "asia"),
    _token("stripe-key", "a Stripe key", r"\b(?:(?:sk|rk)_(?:live|test)_[0-9A-Za-z]{16,}|whsec_[0-9A-Za-z+/]{24,})", "k_live_", "k_test_", "whsec_"),
    _token(
        "slack-token",
        "a Slack token or webhook",
        r"\bxox[abeoprs]-[A-Za-z0-9-]{10,}|hooks\.slack\.com/services/T[A-Z0-9]+/B[A-Z0-9]+/[A-Za-z0-9]+",
        "xox",
        "hooks.slack.com",
    ),
    _token("discord-webhook", "a Discord webhook", r"\bdiscord(?:app)?\.com/api/webhooks/\d{10,}/[A-Za-z0-9_-]{20,}", "/api/webhooks/"),
    _token("neon-key", "a Neon API key", r"\bnapi_[a-z0-9]{32,}", "napi_"),
    _token("resend-key", "a Resend API key", r"\bre_[A-Za-z0-9]{6,12}_[A-Za-z0-9]{20,}", "re_"),
    _token("jwt", "a JSON web token", r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}", "eyj"),
    Rule(
        "credential-url",
        "a password in a URL",
        re.compile(r"\b[A-Za-z][A-Za-z0-9+.-]{1,20}://[^\s:/@'\"`<>]{1,128}:[^\s@/'\"`]{1,256}@[^\s'\"`]{1,256}"),
        ("://",),
        _names_no_real_login,
    ),
)

SECRET_FILES: Final[re.Pattern[str]] = re.compile(
    r"(?:^|/)(?:\.env(?:\.[^/]*)?|\.dev\.vars(?:\.[^/]*)?|\.netrc|\.pypirc|id_(?:rsa|dsa|ecdsa|ed25519)|credentials\.json|service[-_]?account[^/]*\.json"
    r"|[^/]+\.(?:pem|p12|pfx|key|mobileprovision))$",
    re.IGNORECASE,
)
SAMPLE_FILE: Final[re.Pattern[str]] = re.compile(r"\.(?:example|sample|template|dist)$", re.IGNORECASE)


# People and machines

STAND_IN_NAMES: Final[frozenset[str]] = frozenset({
    "alice", "all", "app", "bob", "default", "example", "linuxbrew", "me", "name", "node", "player", "public", "runner", "runneradmin",
    "shared", "someone", "tester", "ubuntu", "user", "username", "vscode", "x", "you", "your-name", "your_name", "yourname",
})  # fmt: skip


def _names_nobody(match: re.Match[str]) -> bool:
    name: str = next(group for group in match.groups() if group is not None)
    return name.rstrip("._-").lower() in STAND_IN_NAMES


HOME_PATHS: Final[tuple[Rule, ...]] = (
    Rule(
        "home-path",
        "the home folder of an account",
        re.compile(
            r"(?<![\w.~-])(?:/(?:mnt/)?[a-z])?/(?:Users|home)/([A-Za-z0-9._-]{1,64})"
            r"|(?<![A-Za-z0-9])[A-Za-z]:[\\/]{1,4}[Uu]sers[\\/]{1,4}([A-Za-z0-9._-]{1,64})"
        ),
        ("/users/", "/home/", ":\\", ":/"),
        _names_nobody,
    ),
)

PUBLIC_ADDRESS: Final[re.Pattern[str]] = re.compile(
    r"git@.*|noreply@github\.com|.*@users\.noreply\.github\.com|.*@(?:.*\.)?(?:example\.(?:com|org|net)|example|test|invalid|localhost)",
    re.IGNORECASE,
)


def _is_public_address(match: re.Match[str]) -> bool:
    return PUBLIC_ADDRESS.fullmatch(match.group(0)) is not None


EMAILS: Final[tuple[Rule, ...]] = (
    Rule(
        "email",
        "an email address",
        # The lookbehind and the bounds keep a megabyte of base64 from being read again for each of its letters.
        re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]{1,64}@(?!\dx\.)(?:[A-Za-z0-9-]{1,63}\.){1,8}[A-Za-z]{2,24}\b"),
        ("@",),
        _is_public_address,
        noisy=True,
    ),
)

NETWORK: Final[tuple[Rule, ...]] = (
    Rule(
        "tailnet-host",
        "a tailnet host name",
        re.compile(r"(?<![A-Za-z0-9.-])(?:[a-z0-9-]{1,63}\.){1,4}ts\.net\b", re.IGNORECASE),
        ("ts.net",),
        lambda match: match.group(0).lower().split(".")[-3] == "example",
    ),
    Rule(
        "private-address",
        "a private network address",
        re.compile(r"(?<![\d.])(?:10\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])|192\.168|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7]))\.\d{1,3}\.\d{1,3}(?![\d.]*\d)"),
        ("10.", "172.", "192.168.", "100."),
        noisy=True,
    ),
)

ATTRIBUTION: Final[tuple[Rule, ...]] = (
    Rule("co-author", "a co-author line", re.compile(r"^\s*co-authored-by\s*:", re.IGNORECASE | re.MULTILINE), ("co-authored-by",), message_only=True),
    Rule("generated-by", "a generated-by line", re.compile(r"^\W*generated[ -](?:with|by)\b", re.IGNORECASE | re.MULTILINE), ("generated",), message_only=True),
)

SERVER_ONLY: Final[tuple[Rule, ...]] = (
    Rule("server-only", "a database URL", re.compile(r"\bpostgres(?:ql)?://"), ("postgres",)),
    Rule("server-only", "a Node built-in module", re.compile(r"[\"'`]node:(?:crypto|fs|child_process)\b"), ("node:",)),
    Rule(
        "server-only",
        "the name of a server secret",
        re.compile(r"\b[A-Z][A-Z0-9_]*_(?:CLIENT_SECRET|API_KEY|PRIVATE_KEY|SERVICE_ROLE_KEY|PASSWORD)\b"),
        ("_secret", "_key", "_password"),
    ),
)


@dataclass(frozen=True)
class Preset:
    """A named group of rules for a common case."""

    summary: str
    rules: tuple[Rule, ...]
    secret_files: bool = False
    require: tuple[str, ...] = ()


PRESETS: Final[dict[str, Preset]] = {
    "secrets": Preset("tokens, private keys, passwords in URLs, and files such as .env or *.pem", SECRETS, True),
    "home-paths": Preset("home folders of real accounts on macOS, Linux and Windows", HOME_PATHS),
    "emails": Preset("email addresses, except example domains, GitHub's noreply addresses and --allow-email", EMAILS),
    "network": Preset("tailnet host names and private network addresses", NETWORK),
    "attribution": Preset("co-author and generated-by lines in commit messages", ATTRIBUTION),
    "public-tree": Preset("all of the above, for a repository about to be public", SECRETS + HOME_PATHS + EMAILS + NETWORK + ATTRIBUTION, True),
    "client-bundle": Preset(
        "secrets, home folders and server-only names in a built web page; at least one .js file must be there",
        SECRETS + HOME_PATHS + SERVER_ONLY,
        True,
        ("*.js",),
    ),
}


# The private word list

QUANTIFIERS: Final[str] = "*?{"
SPECIAL: Final[str] = ".^$+*?{}[]()|\\"
REPEAT: Final[re.Pattern[str]] = re.compile(r"\{\d*(?:,\d*)?\}")


def _end_of_class(pattern: str, start: int) -> int:
    """The index after a `[...]` that opens at `start`."""
    index: int = start + 1
    if pattern[index : index + 1] == "^":
        index += 1
    if pattern[index : index + 1] == "]":
        index += 1
    while index < len(pattern) and pattern[index] != "]":
        index += 2 if pattern[index] == "\\" else 1
    return index + 1


def _end_of_group(pattern: str, start: int) -> int:
    """The index after a `(...)` that opens at `start`."""
    depth: int = 0
    index: int = start
    while index < len(pattern):
        char: str = pattern[index]
        if char == "\\":
            index += 2
            continue
        if char == "[":
            index = _end_of_class(pattern, index)
            continue
        depth += (char == "(") - (char == ")")
        index += 1
        if depth == 0:
            break
    return index


def fixed_text(pattern: str) -> str:
    """The longest text every match of `pattern` must hold, in lower case, or "" when that is not plain to see.

    It only decides whether the pattern is worth running, so it gives up ("") rather than guess.
    """
    if "(?x" in pattern:
        return ""
    runs: list[str] = [""]
    index: int = 0
    while index < len(pattern):
        char: str = pattern[index]
        literal: str = ""
        if char == "|":
            return ""
        if char == "(":
            index = _end_of_group(pattern, index)
        elif char == "[":
            index = _end_of_class(pattern, index)
        elif repeat := REPEAT.match(pattern, index):
            index = repeat.end()
        elif char == "\\":
            escaped: str = pattern[index + 1 : index + 2]
            index += 2
            if escaped.isalnum():
                if escaped not in "bBdDsSwWAZ":
                    return ""
            else:
                literal = escaped
        else:
            literal = "" if char in SPECIAL else char
            index += 1
        if literal and pattern[index : index + 1] not in tuple(QUANTIFIERS):
            runs[-1] += literal
        else:
            runs.append("")
    return max(runs, key=len).lower()


def _word_rule(line: str, number: int, source: str) -> Rule:
    kind: str
    rest: str
    kind, _, rest = line.partition(":")
    text: str = rest.strip()
    expression: str
    if kind == "word":
        expression = rf"(?<![A-Za-z0-9]){re.escape(text)}(?![A-Za-z0-9])"
    elif kind == "text":
        expression = re.escape(text)
    elif kind == "re":
        expression = text
    else:
        expression = text = line
    pattern: re.Pattern[str] = _compile(expression, number, source)
    anchor: str = text.lower() if kind in ("word", "text") else fixed_text(expression)
    return Rule(
        "private-word",
        f"line {number} of the word list",
        pattern,
        (anchor,) if anchor else (),
        noisy=len(anchor) < SHORT_IN_BINARY,
        private=True,
    )


def _compile(expression: str, number: int, source: str) -> re.Pattern[str]:
    try:
        pattern: re.Pattern[str] = re.compile(expression, re.IGNORECASE | re.MULTILINE)
    except re.error as error:
        # `error` quotes the pattern, so the message leaves it out and the chain stops here.
        raise RulesError(f"{source}: line {number} is not a valid regular expression (at character {error.pos})") from None
    if pattern.search("") is not None:
        raise RulesError(f"{source}: line {number} matches empty text, so it would match everything")
    return pattern


def read_words(path: Path) -> tuple[list[Rule], list[re.Pattern[str]]]:
    """Read a private word list: the words to look for, and the text that is fine although a word is in it."""
    try:
        text: str = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as error:
        raise RulesError(f"cannot read the word list: {type(error).__name__}") from error
    words: list[Rule] = []
    allowed: list[re.Pattern[str]] = []
    for number, raw in enumerate(text.splitlines(), 1):
        line: str = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("allow:"):
            allowed.append(_compile(line.removeprefix("allow:").strip(), number, "word list"))
        else:
            words.append(_word_rule(line, number, "word list"))
    if not words:
        raise RulesError("the word list has no words in it")
    return words, allowed


# Env files

ASSIGNMENT: Final[re.Pattern[str]] = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_.-]*)\s*=[ \t]*(.*)$")


def env_values(text: str) -> dict[str, str]:
    """The names and values of an env file. A quoted value may run over several lines."""
    values: dict[str, str] = {}
    lines: Iterator[str] = iter(text.splitlines())
    for line in lines:
        match: re.Match[str] | None = ASSIGNMENT.match(line)
        if match is None:
            continue
        name: str = match.group(1)
        value: str = match.group(2)
        quote: str = value[:1]
        if quote and quote in "\"'`":
            value = value[1:]
            while quote not in value:
                following: str | None = next(lines, None)
                if following is None:
                    break
                value += "\n" + following
            value = value.split(quote, 1)[0]
        else:
            value = re.split(r"\s#", value, maxsplit=1)[0].strip()
        values[name] = value
    return values


def read_values(path: Path, public_names: Sequence[str] = ()) -> tuple[list[Rule], list[str]]:
    """A rule for each value of an env file, and the names whose value is too short to look for."""
    try:
        values: dict[str, str] = env_values(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError) as error:
        raise RulesError(f"cannot read the env file {path}: {type(error).__name__}") from error
    rules: list[Rule] = []
    too_short: list[str] = []
    for name, value in values.items():
        if name in public_names or not value:
            continue
        pieces: list[str] = [piece.strip() for piece in re.split(r"\n|\\n", value)]
        long_pieces: list[str] = [piece for piece in pieces if len(piece) >= MIN_VALUE_LENGTH and not piece.startswith("-----")]
        if not long_pieces:
            too_short.append(name)
        for piece in long_pieces:
            rules.append(Rule("env-value", f"the value of {name}", re.compile(re.escape(piece)), (piece.lower(),), private=True))
    if not rules:
        raise RulesError(f"the env file {path} has no value of {MIN_VALUE_LENGTH} characters or more to look for")
    return rules, too_short


# Putting them together


def path_matches(glob: str, path: str) -> bool:
    """`*` matches `/` too. A glob without a `/` is matched against the file's own name."""
    return fnmatch.fnmatchcase(path if "/" in glob else path.rsplit("/", 1)[-1], glob)


@dataclass(frozen=True)
class Allowance:
    """One line of an allow file: findings of this rule in files that match are not reported."""

    rule: str
    glob: str
    line: int


def read_allowances(path: Path) -> list[Allowance]:
    """Read an allow file: `<rule or *> <glob>` on each line, with an optional `# reason`."""
    try:
        text: str = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as error:
        raise RulesError(f"cannot read the allow file {path}: {type(error).__name__}") from error
    allowances: list[Allowance] = []
    for number, raw in enumerate(text.splitlines(), 1):
        parts: list[str] = re.split(r"(?:^|\s)#", raw, maxsplit=1)[0].split(maxsplit=1)
        if not parts:
            continue
        if len(parts) != 2:
            raise RulesError(f"{path}: line {number} needs a rule name and a file, such as `email LICENSE`")
        allowances.append(Allowance(parts[0], parts[1].strip(), number))
    return allowances


@dataclass(frozen=True)
class Hit:
    """Where in a text a rule matched."""

    rule: Rule
    start: int
    end: int


UNESCAPE: Final[re.Pattern[str]] = re.compile(r"(?:%[0-9A-Fa-f]{2})+|\\u00[0-9A-Fa-f]{2}|&#(?:[0-9]{1,5}|[xX][0-9A-Fa-f]{1,4});|\\/")


def _decode_escape(match: re.Match[str]) -> str:
    text: str = match.group(0)
    decoded: str
    if text.startswith("%"):
        decoded = urllib.parse.unquote(text)
    elif text.startswith("\\u"):
        decoded = chr(int(text[2:], 16))
    elif text == "\\/":
        decoded = "/"
    else:
        number: str = text[2:-1]
        decoded = chr(int(number[1:], 16) if number[0] in "xX" else int(number))
    # A new line here would move every line number after it.
    return decoded.replace("\n", " ").replace("\r", " ")


def unescaped(text: str) -> str | None:
    """The text with %2F, \\u002f, &#47; and \\/ turned back into what they stand for, or None when it has none."""
    changed: str = UNESCAPE.sub(_decode_escape, text)
    return None if changed == text else changed


class RuleSet:
    """The rules of one run, ready to search text with."""

    def __init__(
        self,
        rules: Iterable[Rule],
        allowed: Iterable[re.Pattern[str]] = (),
        allowed_emails: Iterable[str] = (),
        secret_files: bool = False,
        forbidden_files: Iterable[str] = (),
        commit_emails: Iterable[str] = (),
    ) -> None:
        self.rules: Final[tuple[Rule, ...]] = tuple(rules)
        self.allowed_emails: Final[frozenset[str]] = frozenset(email.strip().lower() for email in allowed_emails if email.strip())
        self.commit_emails: Final[frozenset[str]] = self.allowed_emails | {email.strip().lower() for email in commit_emails if email.strip()}
        emails: list[re.Pattern[str]] = [re.compile(rf"(?<![\w.%+-]){re.escape(email)}(?![\w-])", re.IGNORECASE) for email in sorted(self.allowed_emails)]
        self._allowed: Final[tuple[tuple[str, re.Pattern[str]], ...]] = tuple((fixed_text(pattern.pattern), pattern) for pattern in (*allowed, *emails))
        self.secret_files: Final[bool] = secret_files
        self.forbidden_files: Final[tuple[str, ...]] = tuple(forbidden_files)
        self.beyond_ascii: Final[bool] = any(not anchor.isascii() for rule in self.rules for anchor in rule.anchors) or any(
            rule.private and not rule.anchors and not rule.pattern.pattern.isascii() for rule in self.rules
        )

    def find(self, text: str, *, message: bool = False, noisy: bool | None = None) -> Iterator[Hit]:
        """Every match. `noisy` picks only the noisy rules (True), only the others (False), or all of them (None)."""
        cleared: str = text
        lowered: str = text.lower()
        for anchor, pattern in self._allowed:
            if anchor in lowered:
                cleared = pattern.sub(lambda match: " " * len(match.group(0)), cleared)
                lowered = cleared.lower()
        for rule in self.rules:
            if (rule.message_only and not message) or (noisy is not None and rule.noisy is not noisy):
                continue
            for anchor in rule.anchors:
                if anchor in lowered:
                    break
            else:
                if rule.anchors:
                    continue
            for match in rule.pattern.finditer(cleared):
                if rule.is_stand_in is None or not rule.is_stand_in(match):
                    yield Hit(rule, match.start(), match.end())

    def masked(self, text: str) -> str:
        """The text with every private word and env value in it replaced, so that it can be printed."""
        spans: list[tuple[int, int]] = sorted((hit.start, hit.end) for hit in self.find(text) if hit.rule.private)
        parts: list[str] = []
        done: int = 0
        for start, end in spans:
            if end > done:
                parts.append(text[done:start] if start >= done else "")
                parts.append("***" if start >= done else "")
                done = end
        return "".join(parts) + text[done:]
