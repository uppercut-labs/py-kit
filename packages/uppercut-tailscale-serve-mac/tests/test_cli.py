from __future__ import annotations

import json
import sys

import pytest

from uppercut_tailscale_serve_mac.cli import main

from .conftest import HOST, Machine, web

pytestmark: pytest.MarkDecorator = pytest.mark.skipif(
    sys.platform == "win32", reason="the package is for macOS and Linux"
)


def run(machine: Machine, *arguments: str) -> int:
    program: str | None = machine.cli.executable
    assert program is not None
    return main([*arguments, "--executable", program])


def test_a_whole_round(machine: Machine, capsys: pytest.CaptureFixture[str]) -> None:
    machine.load(web({"/": "http://127.0.0.1:8787"}))
    target: str = "http://127.0.0.1:8766/docs"
    assert run(machine, "add", "/docs", target, "--what-if") == 0
    assert run(machine, "add", "/docs", target) == 0
    assert run(machine, "add", "/docs", target) == 0
    assert run(machine, "list") == 0
    assert run(machine, "remove", "/docs", "--target", target) == 0
    assert run(machine, "remove", "/docs", "--target", target) == 0
    assert run(machine, "free-port", "443", "450") == 0
    assert capsys.readouterr().out.splitlines() == [
        f"What if: Added /docs on port 443 -> {target}",
        f"Added https://{HOST}/docs -> {target}",
        f"Unchanged https://{HOST}/docs -> {target}",
        f"https://{HOST}/ Proxy http://127.0.0.1:8787",
        f"https://{HOST}/docs Proxy {target}",
        "Removed /docs on port 443",
        "Absent /docs on port 443",
        "444",
    ]


def test_json_has_the_names_of_the_powershell_module(machine: Machine, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(machine, "add", "/docs", "http://127.0.0.1:8766", "--json") == 0
    assert json.loads(capsys.readouterr().out) == {
        "Path": "/docs",
        "HttpsPort": 443,
        "Target": "http://127.0.0.1:8766",
        "Changed": True,
        "Action": "Added",
        "Url": f"https://{HOST}/docs",
    }
    assert run(machine, "list", "--json") == 0
    assert set(json.loads(capsys.readouterr().out)[0]) == {"HostPort", "HttpsPort", "Mount", "Kind", "Target", "Url"}


def test_a_refusal_is_exit_code_1_and_one_line(machine: Machine, capsys: pytest.CaptureFixture[str]) -> None:
    machine.load(web({"/docs": "http://127.0.0.1:1"}))
    assert run(machine, "add", "/docs", "http://127.0.0.1:2") == 1
    assert capsys.readouterr() == (
        "",
        (
            "tailscale-serve-mac: The Serve path '/docs' on port 443 already maps to Proxy http://127.0.0.1:1. "
            "Use --force to replace it. It was left unchanged.\n"
        ),
    )
    assert run(machine, "add", "/docs", "http://127.0.0.1:2", "--force") == 0


@pytest.mark.parametrize(
    "arguments",
    [
        ["add", "docs", "http://127.0.0.1:1"],
        ["add", "/docs", "127.0.0.1:1"],
        ["remove", "/docs", "--https-port", "70000"],
        ["free-port", "8499", "8470"],
    ],
)
def test_arguments_that_can_never_work_are_exit_code_2(machine: Machine, arguments: list[str]) -> None:
    assert run(machine, *arguments) == 2
    assert machine.changes() == []


@pytest.mark.parametrize("arguments", [[], ["add", "/docs"], ["funnel", "/docs"], ["free-port", "8470"]])
def test_wrong_arguments_are_exit_code_2(arguments: list[str]) -> None:
    with pytest.raises(SystemExit) as caught:
        main(arguments)
    assert caught.value.code == 2
