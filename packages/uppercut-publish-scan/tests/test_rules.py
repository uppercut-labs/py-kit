"""The word list, env values, presets and what counts as fine. No real token is written out here: each is put together."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Final

import pytest

from uppercut_publish_scan.rules import env_values, fixed_text, read_words

from .conftest import WORD, Outcome, Project, Scan


def test_the_output_never_holds_the_private_text(project: Project, scan: Scan, words: Path) -> None:
    words.write_text("quill(?:feather|pen)\n", encoding="utf-8")
    project.commit(f"docs/{WORD}/plan.md", f"the {WORD} plan\n", f"About {WORD}")
    for extra in ((), ("--json",)):
        outcome: Outcome = scan("--tree", "--history", "--words", words, *extra)
        assert outcome.code == 1
        assert "quill" not in outcome.out + outcome.err
        assert "docs/***/plan.md" in outcome.out


def test_a_broken_expression_is_named_by_its_line_only(project: Project, scan: Scan, words: Path) -> None:
    project.commit("a.txt", "one\n")
    words.write_text(f"fine\n{WORD}(\n", encoding="utf-8")
    outcome: Outcome = scan("--words", words)
    assert outcome.code == 2
    assert "line 2" in outcome.err
    assert WORD not in outcome.err


@pytest.mark.parametrize("line", ["a*", "", "# only a comment", "allow:only this"])
def test_a_list_that_would_match_everything_or_nothing_is_refused(project: Project, scan: Scan, words: Path, line: str) -> None:
    project.commit("a.txt", "one\n")
    words.write_text(line + "\n", encoding="utf-8")
    assert scan("--words", words).code == 2


def test_a_missing_word_list_is_refused(project: Project, scan: Scan, tmp_path: Path) -> None:
    project.commit("a.txt", "one\n")
    assert scan("--preset", "secrets", "--words", tmp_path / "gone.txt").code == 2
    assert scan("--preset", "secrets", env={"PUBLISH_SCAN_WORDS": str(tmp_path / "gone.txt")}).code == 2


def test_no_rules_at_all_is_refused(project: Project, scan: Scan) -> None:
    project.commit("a.txt", "one\n")
    assert scan("--tree").code == 2


def test_the_word_list_itself_must_not_be_in_the_tree(project: Project, scan: Scan) -> None:
    project.commit("a.txt", "one\n")
    listing: Path = project.write("release/words.txt", r"q\w+l\sfeather" + "\n")
    outcome: Outcome = scan("--words", listing)
    assert outcome.code == 1
    assert "release/words.txt: word-list" in outcome.out


def test_kinds_of_line(project: Project, scan: Scan, words: Path) -> None:
    words.write_text("word:oriel\ntext:a.b\nre:mar+ow\nallow:oriel windows?\n", encoding="utf-8")
    project.commit("a.txt", "oriels\naxb\noriel window\n")
    assert scan("--words", words).code == 0
    project.commit("a.txt", "Oriel\nA.B\nMARRROW\noriel window and oriel\n")
    lines: list[str] = scan("--words", words).out.splitlines()
    assert [line.split(": ", 1)[0] for line in lines[:4]] == ["a.txt:1", "a.txt:4", "a.txt:2", "a.txt:3"]


@pytest.mark.parametrize(
    ("pattern", "expected"),
    [
        (r"\bquill\b", "quill"),
        (r"Quill[\s_-]*Feather", "feather"),
        (r"quills?", "quill"),
        (r"quil{2}", "qui"),
        (r"quil+x", "quil"),
        (r"ab[0-9]{10,12}", "ab"),
        (r"[a-z]{12}", ""),
        (r"x{2}y{,3}z", "z"),
        (r"a\{12\}", "a{12}"),
        (r"\d{16}", ""),
        (r"[a-z]{2,12}-x", "-x"),
        (r"ab{3}\{4", "{4"),
        (r"(?:one|two)three", "three"),
        (r"one|two", ""),
        (r"[a|b]cd", "cd"),
        (r"[]x]yz", "yz"),
        (r"a\.b\.c", "a.b.c"),
        (r"(a)\1bcd", ""),
        (r"ab\tcd", ""),
        (r"(x(y|z)[)]w)tail", "tail"),
    ],
)
def test_fixed_text_is_in_every_match(pattern: str, expected: str) -> None:
    assert fixed_text(pattern) == expected
    re.compile(pattern)


def test_an_ordinary_expression_list_finds_what_running_each_one_finds(tmp_path: Path) -> None:
    patterns: list[str] = [r"\bmarrow\s+gate\b", r"c:\\work\\oriel", r"(?<!un)tidewick\d*", r"[a-c]\d{3}-lamp", r"ox\d{10,12}", r"sorrel(?=\.local)", r"x?yarrow"]
    text: str = "Marrow  Gate C:\\Work\\Oriel untidewick tidewick7 b123-LAMP sorrel.local xYarrow yarrow OX12345678901"
    path: Path = tmp_path / "list"
    path.write_text("\n".join(patterns), encoding="utf-8")
    for rule, pattern in zip(read_words(path)[0], patterns, strict=True):
        assert rule.anchors[0] in text.lower()
        assert len(rule.pattern.findall(text)) == len(re.findall(pattern, text, re.IGNORECASE)) > 0


def test_a_number_known_by_its_length_is_found(project: Project, scan: Scan, words: Path) -> None:
    words.write_text("\\d{16}\nMR-\\d{12}\n", encoding="utf-8")
    project.commit("a.txt", "4000333322224444\nmr-000333322224\n")
    lines: list[str] = scan("--words", words).out.splitlines()
    assert [line.split(": ", 1)[0] for line in lines[:2]] == ["a.txt:1", "a.txt:2"]


# Env values


def test_a_value_of_an_env_file_is_found_and_only_named(project: Project, scan: Scan, tmp_path: Path) -> None:
    secret: str = "tidewick-0917-lantern"
    env: Path = tmp_path / "app.env"
    env.write_text(f'export MODE=production\nAPI_TOKEN="{secret}"  # rotate in May\nSITE_ID=0123456789abcdef\n', encoding="utf-8")
    project.commit("dist/app.js", f'fetch("/x?k=site");const k="{secret}";const s="0123456789abcdef"\n')
    outcome: Outcome = scan("--values-from", env, "--public-value", "SITE_ID")
    assert outcome.code == 1
    assert "dist/app.js:1: env-value: the value of API_TOKEN" in outcome.out
    assert secret not in outcome.out
    assert "SITE_ID" not in outcome.out
    assert "too short to look for" in outcome.out
    assert "MODE" in outcome.out


def test_an_escaped_value_is_found(project: Project, scan: Scan, tmp_path: Path) -> None:
    env: Path = tmp_path / "app.env"
    env.write_text("DB_PASSWORD=tide/wick+lantern=9\n", encoding="utf-8")
    project.commit("a.txt", "https://db.example.com/?p=tide%2Fwick%2Blantern%3D9\n")
    assert "a.txt:1: env-value" in scan("--values-from", env).out


def test_env_files_are_parsed_like_a_shell_does() -> None:
    text: str = "A=plain value # note\nB='one # two'\nC=\"first\nsecond\"\nexport D = spaced\n#E=no\nF=a#b\n"
    assert env_values(text) == {"A": "plain value", "B": "one # two", "C": "first\nsecond", "D": "spaced", "F": "a#b"}


def test_an_env_file_with_nothing_to_look_for_is_refused(project: Project, scan: Scan, tmp_path: Path) -> None:
    project.commit("a.txt", "one\n")
    env: Path = tmp_path / "app.env"
    env.write_text("MODE=dev\n", encoding="utf-8")
    assert scan("--values-from", env).code == 2


# Presets

LETTERS: Final[str] = "aB3dE5gH7jK9mN1pQ3sT5vW7yZ9bC1dF3gH5"
TOKENS: Final[dict[str, str]] = {
    "private-key": "-----BEGIN " + "RSA PRIVATE KEY-----",
    "github-token": "gh" + "p_" + LETTERS,
    "npm-token": "np" + "m_" + LETTERS,
    "pypi-token": "py" + "pi-" + LETTERS + LETTERS,
    "model-key": "s" + "k-ant-" + LETTERS,
    "google-key": "AI" + "za" + LETTERS[:35],
    "aws-key": "AK" + "IA" + "ABCDEFGHIJ234567",
    "stripe-key": "sk" + "_live_" + LETTERS,
    "slack-token": "xo" + "xb-" + "1234567890-" + LETTERS,
    "discord-webhook": "https://discord.com/api" + "/webhooks/123456789012345678/" + LETTERS,
    "neon-key": "na" + "pi_" + LETTERS.lower(),
    "resend-key": "r" + "e_" + LETTERS[:8] + "_" + LETTERS[:24],
    "jwt": "ey" + "J" + LETTERS + ".ey" + "J" + LETTERS + "." + LETTERS,
    "credential-url": "postgres://app:" + "l4ntern-w1ck@db.internal/app",
}


PLACEHOLDERS: Final[tuple[str, ...]] = (
    "$PASSWORD", "$DB_PASS2", "$dbPassword", "$pw", "$1", "$$PGPASSWORD", "${PASSWORD}", "$${PW}", "${env:PW}", "${encodeURIComponent(pw)}",
    "$(password)", "{password}", "{0}", "{}", "{self.pw}", "{quote(pw)}", "{{password}}", "{{.Password}}", "<password>", "<your-password>",
    "${A}{b}", "%s", "***",
)  # fmt: skip
PASSWORDS: Final[tuple[str, ...]] = (
    "$Lantern9wick", "$2b$10$abc", "${l4ntern", "{l4ntern-w1ck", "{l4n#tern}", "<l4ntern-w1ck", "$PASSWORDx9", "$w1ck", "${A}l4ntern",
)  # fmt: skip


@pytest.mark.parametrize("password", PLACEHOLDERS)
def test_a_place_for_a_password_is_not_a_password(project: Project, scan: Scan, password: str) -> None:
    project.write("a.txt", f"postgres://app:{password}@db.internal/app\n")
    assert scan("--preset", "secrets").code == 0


@pytest.mark.parametrize("password", PASSWORDS)
def test_a_password_that_starts_like_a_placeholder_is_found(project: Project, scan: Scan, password: str) -> None:
    project.write("a.txt", f"postgres://app:{password}@db.internal/app\n")
    outcome: Outcome = scan("--preset", "secrets")
    assert outcome.code == 1
    assert "a.txt:1: credential-url" in outcome.out


@pytest.mark.parametrize("name", sorted(TOKENS))
def test_every_kind_of_token_is_found_in_text_and_in_a_binary(project: Project, scan: Scan, name: str) -> None:
    project.write("a.txt", f"value: {TOKENS[name]} end\n")
    project.write("b.bin", b"\0\1\2" + TOKENS[name].encode() + b"\0")
    outcome: Outcome = scan("--preset", "secrets", "--json")
    found: list[tuple[str, str]] = [(entry["file"], entry["rule"]) for entry in json.loads(outcome.out)["findings"]]
    assert ("a.txt", name) in found
    assert ("b.bin", name) in found
    assert TOKENS[name] not in outcome.out


# Joined here, so that this file has no tailnet address of its own.
TAILNET: Final[str] = "ts" + ".net"
FINE: Final[str] = """
/home/user/app /home/runner/work /Users/you/code C:\\Users\\runneradmin\\x C:\\\\Users\\\\<name> /Users/$USER ~/home/plan
https://site.example/home/account
postgres://app:password@db/app postgres://u:${PASSWORD}@h/db https://user:pw@host/x redis://a:b1b2b3@localhost:6379 http://a:c1@db.example.com/
sam@example.com git@github.com:one/two.git 123+sam@users.noreply.github.com icon@2x.png left-pad@1.2.3 noreply@github.com
risk-management-of-the-whole-project sk-loading-spinner-large-wrapper task-0123456789012345678901234567890
1.10.0.0.1 110.1.2.3
"""


def test_stand_ins_are_fine(project: Project, scan: Scan) -> None:
    project.write("README.md", f"{FINE}host.example.{TAILNET}\n")
    outcome: Outcome = scan("--preset", "public-tree")
    assert (outcome.code, outcome.out) == (0, "publish-scan: clean (looked at 1 file)\n")


@pytest.mark.parametrize(
    ("text", "rule"),
    [
        ("see /Users/marrow/code", "home-path"),
        ("see /home/marrow", "home-path"),
        ("see C:\\\\Users\\\\Marrow\\\\code", "home-path"),
        ("see c:/users/marrow", "home-path"),
        ("see /c/Users/marrow/x", "home-path"),
        ("see /mnt/c/Users/marrow/x", "home-path"),
        ("see file:///Users/marrow/x", "home-path"),
        ("open?path=%2FUsers%2Fmarrow%2Fx", "home-path"),
        ('{"path":"\\/home\\/marrow\\/x"}', "home-path"),
        ("<a href='mailto:marrow&#64;tidewick.io'>", "email"),
        ("Marrow <marrow@tidewick.io>", "email"),
        (f"ssh lamp.tail1234.{TAILNET}", "tailnet-host"),
        (f"ssh lamp.not-example.{TAILNET}", "tailnet-host"),
        ("ssh 192.168.1.20", "private-address"),
        ("ssh 100.101.102.103", "private-address"),
    ],
)
def test_real_ones_are_found(project: Project, scan: Scan, text: str, rule: str) -> None:
    project.write("README.md", f"first\n{text}\n")
    assert f"README.md:2: {rule}: " in scan("--preset", "public-tree").out


@pytest.mark.parametrize("name", [".env", ".env.production", "keys/deploy.pem", "id_ed25519", "service-account-prod.json", ".dev.vars"])
def test_files_that_hold_secrets_are_found_by_name(project: Project, scan: Scan, name: str) -> None:
    project.commit(name, "x\n")
    assert "secret-file" in scan("--history", "--preset", "secrets").out


def test_a_sample_env_file_is_fine(project: Project, scan: Scan) -> None:
    project.commit(".env.example", "API_KEY=\n")
    assert scan("--history", "--preset", "secrets").code == 0


def test_a_megabyte_on_one_line_does_not_stall(project: Project, scan: Scan) -> None:
    project.write("bundle.js", "aB3+/x" * 300_000 + "@" + "aB3-x." * 100_000)
    assert scan("--preset", "public-tree").code == 0


# A built page


def test_a_built_page_with_a_server_name_fails(project: Project, scan: Scan) -> None:
    project.write("dist/assets/deep/app-1a2b.js", 'x.env.OIDC_CLIENT_SECRET;fetch("https://models.example.com")')
    project.write("dist/index.html", "<script src=assets/deep/app-1a2b.js></script>")
    assert "server-only" in scan("--folder", "dist", "--preset", "client-bundle").out
    assert 'contains "models.example.com"' in scan("--folder", "dist", "--forbid", "models.example.com").out


def test_a_build_without_scripts_fails(project: Project, scan: Scan) -> None:
    project.write("dist/index.html", "<p>hello</p>")
    outcome: Outcome = scan("--folder", "dist", "--preset", "client-bundle")
    assert outcome.code == 1
    assert "no file matches *.js" in outcome.out


def test_a_source_map_can_be_forbidden(project: Project, scan: Scan) -> None:
    project.write("dist/app.js", "1")
    project.write("dist/app.js.map", "{}")
    assert scan("--folder", "dist", "--preset", "client-bundle").code == 0
    assert "app.js.map: forbidden-file" in scan("--folder", "dist", "--forbid-file", "*.map").out


# People in commits


def test_every_commit_must_use_an_allowed_address(project: Project, scan: Scan, words: Path) -> None:
    project.commit("a.txt", "write to press@tidewick.io\n")
    outcome: Outcome = scan("--history", "--words", words, "--allow-email", "press@tidewick.io")
    assert "the author email is not one of the allowed addresses" in outcome.out
    assert "the committer email" in outcome.out
    assert "sam@example.com" not in outcome.out
    allowed: dict[str, str] = {"PUBLISH_SCAN_ALLOWED_EMAILS": "press@tidewick.io, Sam@example.com"}
    assert scan("--history", "--preset", "public-tree", env=allowed).code == 0


def test_an_address_for_commits_is_still_looked_for_in_files(project: Project, scan: Scan, words: Path) -> None:
    words.write_text("sam@example\n", encoding="utf-8")
    project.commit("a.txt", "fine\n")
    assert scan("--tree", "--history", "--words", words, "--commit-email", "Sam@example.com").code == 0
    assert "the author email is not one" in scan("--history", "--words", words, "--commit-email", "press@tidewick.io").out
    project.write("a.txt", "write to sam@example.com\n")
    assert "a.txt:1: private-word" in scan("--tree", "--words", words, "--commit-email", "sam@example.com").out


@pytest.mark.parametrize("line", ["Co-Authored-By: Someone <someone@example.com>", "\U0001f916 Generated with [a tool](https://example.com)"])
def test_attribution_lines_are_found_in_messages_and_not_in_files(project: Project, scan: Scan, line: str) -> None:
    project.commit("notes.md", f"{line}\n", "Add notes")
    assert scan("--history", "--preset", "attribution").code == 0
    project.commit("b.txt", "b\n", f"Add b\n\n{line}")
    assert scan("--history", "--preset", "attribution").code == 1


# What is fine


def test_an_allow_file_names_rule_and_place(project: Project, scan: Scan, tmp_path: Path) -> None:
    project.write("LICENSE", "Copyright marrow@tidewick.io\n")
    project.write("src/a.py", "# marrow@tidewick.io\n")
    allow: Path = tmp_path / "allow"
    allow.write_text("# reviewed\nemail LICENSE  # the author's own line\njwt nothing/*\n", encoding="utf-8")
    outcome: Outcome = scan("--preset", "emails", "--allow", allow)
    assert "src/a.py:1" in outcome.out
    assert "LICENSE:1" not in outcome.out
    assert "note: allow file line 3 matched nothing" in outcome.out
    allow.write_text("email\n", encoding="utf-8")
    assert scan("--preset", "emails", "--allow", allow).code == 2
