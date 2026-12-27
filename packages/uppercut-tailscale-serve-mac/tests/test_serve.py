from __future__ import annotations

import json
import time
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Final

import pytest

from uppercut_tailscale_serve_mac import (
    AddResult,
    RemoveResult,
    ServePath,
    Tailscale,
    TailscaleServeError,
    add_serve_path,
    free_https_port,
    get_serve_paths,
    remove_serve_path,
    serve,
)

from .conftest import HOST, Machine, web

fcntl = pytest.importorskip("fcntl", reason="the package is for macOS and Linux")

ROOT: Final[Mapping[str, object]] = web({"/": "http://127.0.0.1:8787"})


def refused(message: str) -> pytest.RaisesExc[TailscaleServeError]:
    return pytest.raises(TailscaleServeError, match=message)


class TestAdd:
    def test_adds_a_path_and_leaves_the_others(self, machine: Machine) -> None:
        machine.load(ROOT)
        added: AddResult = add_serve_path("/env", "http://127.0.0.1:8799/env", tailscale=machine.cli)
        assert added == AddResult("/env", 443, "http://127.0.0.1:8799/env", True, "Added", f"https://{HOST}/env")
        assert machine.changes() == ["serve --bg --yes --https=443 --set-path=/env http://127.0.0.1:8799/env"]
        assert machine.config() == web({"/": "http://127.0.0.1:8787", "/env": "http://127.0.0.1:8799/env"})

    def test_a_second_call_runs_nothing(self, machine: Machine) -> None:
        add_serve_path("/env", "http://127.0.0.1:8799/env", tailscale=machine.cli)
        again: AddResult = add_serve_path("/env", "http://127.0.0.1:8799/env", tailscale=machine.cli)
        assert (again.action, again.changed) == ("Unchanged", False)
        assert len(machine.changes()) == 1

    def test_a_slash_at_the_end_and_capitals_in_the_target_make_no_difference(self, machine: Machine) -> None:
        machine.load(web({"/env/": "http://LocalHost:8799/env/"}))
        same: AddResult = add_serve_path("/env", "http://localhost:8799/env", tailscale=machine.cli)
        assert (same.path, same.action) == ("/env/", "Unchanged")
        with refused("already maps"):
            add_serve_path("/env", "http://localhost:8799/other", tailscale=machine.cli)
        assert add_serve_path("/ENV", "http://localhost:8799/env", tailscale=machine.cli).action == "Added"

    def test_capitals_in_the_path_of_a_target_do_make_a_difference(self, machine: Machine) -> None:
        machine.load(web({"/docs": "http://127.0.0.1:8766/Docs"}))
        with refused("already maps to Proxy http://127.0.0.1:8766/Docs"):
            add_serve_path("/docs", "http://127.0.0.1:8766/docs", tailscale=machine.cli)
        with refused("not to http://127.0.0.1:8766/docs"):
            remove_serve_path("/docs", target="http://127.0.0.1:8766/docs", tailscale=machine.cli)
        add_serve_path("/docs", "http://127.0.0.1:8766/docs", force=True, tailscale=machine.cli)
        assert machine.config() == web({"/docs": "http://127.0.0.1:8766/docs"})

    def test_a_path_under_an_earlier_name_of_the_machine_is_not_its_own(self, machine: Machine) -> None:
        """Tailscale keeps what was set under the earlier name, and serves it to nobody."""
        earlier: dict[str, object] = {f"old.{HOST}:443": {"Handlers": {"/env": {"Proxy": "http://127.0.0.1:8799"}}}}
        machine.load({"TCP": {"443": {"HTTPS": True}}, "Web": earlier})
        assert remove_serve_path("/env", tailscale=machine.cli).action == "Absent"
        for action in ("Added", "Unchanged"):
            added: AddResult = add_serve_path("/env", "http://127.0.0.1:8799", tailscale=machine.cli)
            assert (added.action, added.url) == (action, f"https://{HOST}/env")
        assert remove_serve_path("/env", tailscale=machine.cli).action == "Removed"
        assert machine.config()["Web"] == earlier

    def test_a_port_that_serves_http_is_not_taken_for_https(self, machine: Machine) -> None:
        plain: dict[str, object] = web({"/env": "http://127.0.0.1:8799"}, 80)
        plain["TCP"] = {"80": {"HTTP": True}}
        machine.load(plain)
        assert [each.url for each in get_serve_paths(tailscale=machine.cli)] == [f"http://{HOST}/env"]
        with refused("Port 80 serves HTTP, not HTTPS"):
            add_serve_path("/env", "http://127.0.0.1:8799", https_port=80, tailscale=machine.cli)
        with refused('port 80 is already serving "http"'):
            add_serve_path("/new", "http://127.0.0.1:8799", https_port=80, tailscale=machine.cli)
        assert machine.config() == plain

    @pytest.mark.parametrize("path", ["/env", "/env/"])
    def test_a_path_that_points_elsewhere_stays_unless_forced(self, machine: Machine, path: str) -> None:
        machine.load(web({path: "http://127.0.0.1:9000"}))
        with refused(f"'{path}' on port 443 already maps to Proxy http://127.0.0.1:9000. Use --force"):
            add_serve_path("/env", "http://127.0.0.1:8799", tailscale=machine.cli)
        assert machine.changes() == []
        updated: AddResult = add_serve_path("/env", "http://127.0.0.1:8799", force=True, tailscale=machine.cli)
        assert (updated.path, updated.action) == (path, "Updated")
        assert machine.config() == web({path: "http://127.0.0.1:8799"})

    def test_a_path_that_serves_text_or_a_folder_is_taken_too(self, machine: Machine) -> None:
        machine.load(
            {
                "TCP": {"443": {"HTTPS": True}},
                "Web": {f"{HOST}:443": {"Handlers": {"/t": {"Text": "hello"}, "/files/": {"Path": "/srv/files"}}}},
            }
        )
        with refused("already maps to Text hello"):
            add_serve_path("/t", "http://127.0.0.1:1", tailscale=machine.cli)
        with refused("already maps to Path /srv/files"):
            add_serve_path("/files", "http://127.0.0.1:1", tailscale=machine.cli)

    def test_a_port_with_funnel_on_is_refused(self, machine: Machine) -> None:
        machine.load({**ROOT, "AllowFunnel": {f"{HOST}:443": True}})
        with refused(r"Funnel is enabled on HTTPS port 443 \(machine.tailnet.example:443\)"):
            add_serve_path("/env", "http://127.0.0.1:8799", tailscale=machine.cli)
        with refused("Funnel is enabled"):
            remove_serve_path("/", allow_root=True, tailscale=machine.cli)
        assert machine.changes() == []
        assert add_serve_path("/env", "http://127.0.0.1:8799", https_port=8443, tailscale=machine.cli).changed

    def test_a_port_with_funnel_on_in_a_terminal_is_refused(self, machine: Machine) -> None:
        with machine.in_a_terminal("funnel", 443):
            with refused(r"Funnel is enabled on HTTPS port 443 \(machine.tailnet.example:443\)"):
                add_serve_path("/env", "http://127.0.0.1:8799", tailscale=machine.cli)
            assert machine.changes() == []

    def test_a_port_that_a_terminal_serves_on_is_left_alone(self, machine: Machine) -> None:
        with machine.in_a_terminal("serve", 8443), refused("foreground listener already exists for port 8443"):
            add_serve_path("/env", "http://127.0.0.1:8799", https_port=8443, tailscale=machine.cli)

    def test_another_https_port(self, machine: Machine) -> None:
        machine.load(ROOT)
        added: AddResult = add_serve_path("/", "http://127.0.0.1:4420", https_port=8460, tailscale=machine.cli)
        assert added.url == f"https://{HOST}:8460/"
        assert machine.changes() == ["serve --bg --yes --https=8460 --set-path=/ http://127.0.0.1:4420"]
        assert len(get_serve_paths(tailscale=machine.cli)) == 2

    def test_a_port_that_forwards_tcp_is_left_alone(self, machine: Machine) -> None:
        forwarding: Mapping[str, object] = {"TCP": {"8789": {"TCPForward": "127.0.0.1:8788"}}}
        machine.load(forwarding)
        with refused("failed with exit code 1.*already serving TCP"):
            add_serve_path("/env", "http://127.0.0.1:8799", https_port=8789, tailscale=machine.cli)
        assert machine.config() == forwarding

    def test_a_required_root(self, machine: Machine) -> None:
        def add(root: str) -> AddResult:
            return add_serve_path("/env", "http://127.0.0.1:8799", require_root=root, tailscale=machine.cli)

        with refused("observed '/ -> <absent>'"):
            add("http://127.0.0.1:8787")
        machine.load(ROOT)
        with refused("Expected the root mapping '/ -> http://127.0.0.1:1111' on port 443, observed '/ -> http://127.0"):
            add("http://127.0.0.1:1111")
        assert machine.changes() == []
        assert add("http://127.0.0.1:8787/").changed

    def test_two_mounts_that_match_are_refused(self, machine: Machine) -> None:
        machine.load(web({"/env": "http://127.0.0.1:1", "/env/": "http://127.0.0.1:2"}))
        for act in (
            lambda: add_serve_path("/env", "http://127.0.0.1:1", force=True, tailscale=machine.cli),
            lambda: remove_serve_path("/env", tailscale=machine.cli),
        ):
            with refused("More than one Serve mapping matches"):
                act()
        assert machine.changes() == []

    def test_what_if_runs_nothing(self, machine: Machine) -> None:
        machine.load(web({"/env": "http://127.0.0.1:1"}))
        would: AddResult = add_serve_path("/new", "http://127.0.0.1:2", what_if=True, tailscale=machine.cli)
        assert (would.action, would.changed) == ("Added", False)
        assert remove_serve_path("/env", what_if=True, tailscale=machine.cli).action == "Removed"
        assert machine.changes() == []

    @pytest.mark.parametrize(
        ("path", "target", "https_port"),
        [
            ("env", "http://127.0.0.1:1", 443),
            ("/e v", "http://127.0.0.1:1", 443),
            ("/a//b", "http://127.0.0.1:1", 443),
            ("/env\n", "http://127.0.0.1:1", 443),
            ("/env", "127.0.0.1:1", 443),
            ("/env", "off", 443),
            ("/env", "http://127.0.0.1:1", 0),
            ("/env", "http://127.0.0.1:1", 65536),
        ],
    )
    def test_wrong_arguments_run_nothing(self, machine: Machine, path: str, target: str, https_port: int) -> None:
        with refused("is not a"):
            add_serve_path(path, target, https_port=https_port, tailscale=machine.cli)
        assert not (machine.folder / "calls").exists()

    def test_runs_at_the_same_time_do_not_disturb_each_other(self, machine: Machine) -> None:
        machine.load(ROOT)

        def add(number: int) -> AddResult:
            return add_serve_path(f"/p{number}", f"http://127.0.0.1:{number}", tailscale=machine.cli)

        with ThreadPoolExecutor(max_workers=4) as pool:
            assert all(result.changed for result in pool.map(add, range(1, 9)))
        assert len(get_serve_paths(tailscale=machine.cli)) == 9


class TestAddGoesWrong:
    @pytest.mark.parametrize(
        ("fault", "message"),
        [
            ("status fails", "Could not read the Tailscale Serve configuration.*is Tailscale running"),
            ("status is not JSON", "was not valid JSON"),
            ("does nothing", r"was not confirmed \(observed '<absent>'\).*Serve is not enabled on your tailnet"),
            ("disturbs another path", "Another Serve mapping on port 443 changed"),
            ("turns Funnel on", "'/env' was added and is public now, because Funnel is enabled on HTTPS port 443"),
            ("status fails after the change", "'/env' was added, but the result could not be confirmed"),
            ("logged out", "did not say what this machine is called"),
        ],
    )
    def test_faults(self, machine: Machine, fault: str, message: str) -> None:
        machine.load(ROOT)
        machine.break_it(fault)
        with refused(message):
            add_serve_path("/env", "http://127.0.0.1:8799", tailscale=machine.cli)

    def test_a_command_that_waits_for_ever_is_stopped(self, machine: Machine) -> None:
        machine.break_it("waits for ever")
        cli: Tailscale = Tailscale(executable=machine.cli.executable, timeout_seconds=1)
        with refused("did not finish in 1 seconds. Serve is not enabled on your tailnet"):
            add_serve_path("/env", "http://127.0.0.1:8799", tailscale=cli)

    def test_nothing_goes_on_after_the_time_limit(self, tmp_path: Path) -> None:
        """Also when `tailscale` is a script that starts the real program, which could make the change later."""
        program: Path = tmp_path / "tailscale"
        program.write_text(f"#!/bin/sh\n(sleep 2; echo late >{tmp_path}/late)\nexit 0\n", encoding="utf-8")
        program.chmod(0o755)
        with refused("did not finish in 0.5 seconds"):
            Tailscale(executable=str(program), timeout_seconds=0.5).run("serve")
        time.sleep(2.5)
        assert not (tmp_path / "late").exists()

    def test_a_home_folder_that_takes_no_lock(self, machine: Machine, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("HOME", "/dev/null")
        with refused("The lock could not be made: .*Nothing was changed"):
            add_serve_path("/env", "http://127.0.0.1:8799", tailscale=machine.cli)

    def test_a_program_that_is_not_there(self) -> None:
        with refused("could not be started"):
            get_serve_paths(tailscale=Tailscale(executable="/no/such/tailscale"))

    def test_waiting_for_another_change_ends(self, machine: Machine, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(serve, "WAIT_SECONDS", 0.3)
        lock: Path = Path.home() / ".local/state/tailscale-serve-mac.lock"
        lock.parent.mkdir(parents=True)
        with lock.open("w", encoding="utf-8") as file:
            fcntl.flock(file, fcntl.LOCK_EX)
            with refused("Another change to Tailscale Serve has held"):
                add_serve_path("/env", "http://127.0.0.1:8799", tailscale=machine.cli)
        assert machine.changes() == []


class TestRemove:
    def test_removes_one_path_and_nothing_else(self, machine: Machine) -> None:
        machine.load(web({"/": "http://127.0.0.1:8787", "/env/": "http://127.0.0.1:8799/env"}))
        removed: RemoveResult = remove_serve_path("/env", tailscale=machine.cli)
        assert removed == RemoveResult("/env/", 443, True, "Removed")
        assert machine.changes() == ["serve --https=443 --set-path=/env/ off"]
        assert machine.config() == ROOT

    def test_an_absent_path_runs_nothing(self, machine: Machine) -> None:
        assert remove_serve_path("/env", tailscale=machine.cli) == RemoveResult("/env", 443, False, "Absent")
        assert machine.changes() == []

    def test_a_path_that_is_not_ours_is_left_alone(self, machine: Machine) -> None:
        machine.load(web({"/env": "http://127.0.0.1:9000"}))
        with refused("maps to Proxy http://127.0.0.1:9000, not to http://127.0.0.1:8799. It was left unchanged"):
            remove_serve_path("/env", target="http://127.0.0.1:8799", tailscale=machine.cli)
        assert machine.changes() == []
        assert remove_serve_path("/env", target="http://127.0.0.1:9000/", tailscale=machine.cli).changed
        assert machine.config() == {}

    def test_the_root_needs_a_word_and_takes_no_other_path_with_it(self, machine: Machine) -> None:
        machine.load(web({"/": "http://127.0.0.1:8787", "/env": "http://127.0.0.1:8799"}))
        with refused("Refusing to remove the root path. Pass --allow-root"):
            remove_serve_path("/", tailscale=machine.cli)
        assert remove_serve_path("/", allow_root=True, tailscale=machine.cli).changed
        assert machine.config() == web({"/env": "http://127.0.0.1:8799"})

    def test_a_path_that_is_still_there_afterwards(self, machine: Machine) -> None:
        machine.load(web({"/env": "http://127.0.0.1:8799"}))
        machine.break_it("does nothing")
        with refused(r"still present after removal \(target 'http://127.0.0.1:8799'\)"):
            remove_serve_path("/env", tailscale=machine.cli)


class TestRead:
    def test_lists_and_filters(self, machine: Machine) -> None:
        first: dict[str, object] = web({"/": "http://127.0.0.1:8787", "/env/": "http://127.0.0.1:8799"})
        second: dict[str, object] = web({"/": "http://127.0.0.1:4420"}, 8460)
        config: dict[str, object] = {}
        for key in ("TCP", "Web"):
            left, right = first[key], second[key]
            assert isinstance(left, dict) and isinstance(right, dict)
            config[key] = {**left, **right}
        machine.load(config)
        assert len(get_serve_paths(tailscale=machine.cli)) == 3
        assert [each.target for each in get_serve_paths(https_port=8460, tailscale=machine.cli)] == [
            "http://127.0.0.1:4420"
        ]
        expected: ServePath = ServePath(f"{HOST}:443", 443, "/env/", "Proxy", "http://127.0.0.1:8799")
        assert get_serve_paths("/env", tailscale=machine.cli) == (expected,)
        assert expected.url == f"https://{HOST}/env/"
        assert get_serve_paths("/missing", tailscale=machine.cli) == ()

    def test_a_free_port_is_one_that_serve_uses_for_nothing(self, machine: Machine) -> None:
        busy: dict[str, object] = web({"/": "http://127.0.0.1:1"}, 8470)
        busy["TCP"] = {"8470": {"HTTPS": True}, "8471": {"TCPForward": "127.0.0.1:22"}}
        machine.load(busy)
        with machine.in_a_terminal("serve", 8472):
            assert free_https_port(range(8470, 8480), tailscale=machine.cli) == 8473
        machine.load(busy)
        with refused("Every one of these ports"):
            free_https_port(range(8470, 8472), tailscale=machine.cli)


def test_the_socket_goes_before_the_command(tmp_path: Path) -> None:
    program: Path = tmp_path / "tailscale"
    program.write_text(f'#!/bin/sh\necho "$*" >>{tmp_path}/calls\necho "{{}}"\n', encoding="utf-8")
    program.chmod(0o755)
    assert get_serve_paths(tailscale=Tailscale(executable=str(program), socket="/var/run/app.sock")) == ()
    assert (tmp_path / "calls").read_text(encoding="utf-8") == "--socket=/var/run/app.sock serve status --json\n"


def test_finds_the_program_when_path_has_none(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    program: Path = tmp_path / "Tailscale"
    program.write_text(f"#!/bin/sh\necho '{json.dumps(ROOT)}'\n", encoding="utf-8")
    program.chmod(0o755)
    monkeypatch.setattr(serve, "OTHER_PLACES", ("/no/such/place", str(program)))
    assert [each.mount for each in get_serve_paths()] == ["/"]
    monkeypatch.setattr(serve, "OTHER_PLACES", ())
    with refused("was not found on PATH"):
        get_serve_paths()
