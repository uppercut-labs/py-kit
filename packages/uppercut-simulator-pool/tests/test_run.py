"""Running a job: it gets a simulator set the way it asked, and the simulator is put back."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Final

import pytest

from .conftest import Mac

PHONE: Final[tuple[str, ...]] = ("--name", "Shop iPhone", "--device", "iPhone 17", "--settle", "0")
TV: Final[tuple[str, ...]] = ("--name", "Shop TV", "--device", "Apple TV", "--settle", "0")
# Prints what the simulator looks like while the command runs.
LOOK: Final[str] = 'python3 -c \'import json,os; s=json.load(open(os.environ["FAKE_SIMCTL"]+"/state.json")); print(json.dumps(s["devices"]))\''


def seen(result: subprocess.CompletedProcess[str]) -> dict[str, object]:
    """The first simulator as the command saw it."""
    assert result.returncode == 0, result.stderr
    devices: list[dict[str, object]] = json.loads(result.stdout)
    return devices[0]


def test_the_command_gets_a_booted_simulator_and_its_id(mac: Mac) -> None:
    result: subprocess.CompletedProcess[str] = mac.pool("run", *PHONE, "--", "sh", "-c", 'echo "$SIMULATOR_UDID $1 $SIMULATOR_NAME"', "sh", "id={udid}")
    udid: object = mac.device("Shop iPhone")["udid"]
    assert result.stdout == f"{udid} id={udid} Shop iPhone\n"
    assert mac.device("Shop iPhone")["boots"] == 1


def test_everything_is_set_and_put_back(mac: Mac, tmp_path: Path) -> None:
    app: Path = tmp_path / "Shop.app"
    app.mkdir()
    wishes: tuple[str, ...] = ("--time", "9:41", "--appearance", "dark", "--text-size", "large", "--contrast", "high")
    rights: tuple[str, ...] = ("--install", str(app), "--grant", "com.example.shop=photos,microphone")
    during: dict[str, object] = seen(mac.pool("run", *PHONE, *wishes, *rights, "--", "sh", "-c", LOOK))
    settings: object = during["settings"]
    assert isinstance(settings, dict)
    assert during["state"] == "Booted"
    assert settings["status_bar"].startswith("--time 9:41 --dataNetwork wifi")
    assert (settings["appearance"], settings["content_size"], settings["increase_contrast"]) == ("dark", "large", "enabled")
    assert settings["privacy"] == "com.example.shop:photos com.example.shop:microphone"
    after: dict[str, object] = mac.device("Shop iPhone")
    assert after["state"] == "Shutdown"
    assert after["settings"] == {"appearance": "light", "content_size": "medium", "increase_contrast": "disabled", "privacy": "", "app": "Shop.app"}


def test_it_is_put_back_after_a_command_that_failed(mac: Mac) -> None:
    assert mac.pool("run", *PHONE, "--appearance", "dark", "--", "sh", "-c", "exit 7").returncode == 7
    assert mac.device("Shop iPhone")["settings"] == {"appearance": "light"}
    assert mac.pool("run", *PHONE, "--", "sh", "-c", "kill -9 $$").returncode == 137
    assert mac.pool("run", *PHONE, "--", "no-such-program").returncode == 127
    assert mac.device("Shop iPhone")["state"] == "Shutdown"


def test_one_that_was_on_stays_on(mac: Mac) -> None:
    mac.add("Shop iPhone")
    mac.change(devices=[{**mac.device("Shop iPhone"), "state": "Booted"}])
    mac.pool("run", *PHONE, "--time", "9:41", "--", "true")
    after: dict[str, object] = mac.device("Shop iPhone")
    assert (after["state"], after["settings"]) == ("Booted", {})


def test_one_that_the_pool_did_not_make_is_put_back_but_never_turned_off(mac: Mac) -> None:
    mac.add("Shop iPhone")
    result: subprocess.CompletedProcess[str] = mac.pool("run", *PHONE, "--appearance", "dark", "--", "true")
    assert (result.returncode, "was not made by the pool, so it stays on" in result.stderr) == (0, True)
    after: dict[str, object] = mac.device("Shop iPhone")
    assert (after["state"], after["settings"]) == ("Booted", {"appearance": "light"})
    refused: subprocess.CompletedProcess[str] = mac.pool("run", *PHONE, "--erase", "--", "true")
    assert (refused.returncode, "was not made by the pool" in refused.stderr) == (69, True)
    assert not any(word in mac.calls() for word in ("shutdown", "erase", "delete"))


def test_a_tv_that_the_pool_did_not_make_is_not_restarted(mac: Mac) -> None:
    mac.add("Shop TV", model="Apple-TV-4K-3rd-generation", system="tvOS-26-4")
    refused: subprocess.CompletedProcess[str] = mac.pool("run", *TV, "--appearance", "dark", "--", "true")
    assert (refused.returncode, "was not made by the pool" in refused.stderr) == (69, True)
    assert "shutdown" not in mac.calls()


def test_keep_booted_leaves_it_on_but_clean(mac: Mac) -> None:
    mac.pool("run", *PHONE, "--keep-booted", "--time", "9:41", "--", "true")
    after: dict[str, object] = mac.device("Shop iPhone")
    assert (after["state"], after["settings"]) == ("Booted", {})


def test_erase_empties_it_first(mac: Mac) -> None:
    mac.pool("run", *PHONE, "--keep-booted", "--", "true")
    during: dict[str, object] = seen(mac.pool("run", *PHONE, "--erase", "--appearance", "dark", "--", "sh", "-c", LOOK))
    assert (during["erased"], during["state"], during["settings"]) == (1, "Booted", {"appearance": "dark"})


def test_a_throwaway_is_deleted(mac: Mac, tmp_path: Path) -> None:
    during: dict[str, object] = seen(mac.pool("run", *PHONE, "--throwaway", "--", "sh", "-c", LOOK))
    assert str(during["name"]).startswith("Shop iPhone ")
    assert mac.names() == []
    assert list((tmp_path / "pool").iterdir()) == []


def test_a_tv_goes_dark_with_a_restart(mac: Mac) -> None:
    during: dict[str, object] = seen(mac.pool("run", *TV, "--appearance", "dark", "--", "sh", "-c", LOOK))
    key: str = "com.apple.uikitservices.userInterfaceStyleMode UserInterfaceStyleMode"
    assert (during["settings"], during["boots"]) == ({key: "2"}, 2)
    assert mac.device("Shop TV")["settings"] == {}


@pytest.mark.parametrize("wish", [("--time", "9:41"), ("--text-size", "large"), ("--contrast", "high")])
def test_what_a_tv_cannot_do_is_refused_before_it_starts(mac: Mac, wish: tuple[str, str]) -> None:
    refused: subprocess.CompletedProcess[str] = mac.pool("run", *TV, *wish, "--", "true")
    assert refused.returncode == 69
    assert "bootstatus" not in mac.calls()


def test_a_watch_comes_with_its_phone(mac: Mac) -> None:
    watch: tuple[str, ...] = ("--name", "Shop Watch", "--device", "Apple Watch", "--phone", "Shop iPhone=iPhone 17", "--settle", "0")
    result: subprocess.CompletedProcess[str] = mac.pool("run", *watch, "--time", "9:41", "--", "sh", "-c", 'echo "$SIMULATOR_UDID $SIMULATOR_PHONE_UDID"')
    phone, wrist = mac.device("Shop iPhone"), mac.device("Shop Watch")
    assert result.stdout == f"{wrist['udid']} {phone['udid']}\n", result.stderr
    assert (phone["state"], wrist["state"]) == ("Shutdown", "Shutdown")
    mac.pool("run", *watch, "--", "true")
    assert mac.calls().count("\npair ") == 1


def test_a_missing_app_is_refused_before_a_boot(mac: Mac) -> None:
    refused: subprocess.CompletedProcess[str] = mac.pool("run", *PHONE, "--install", "/no/Shop.app", "--", "true")
    assert refused.returncode == 69
    assert "there is no app at /no/Shop.app" in refused.stderr
    assert "bootstatus" not in mac.calls()


def test_a_setting_that_fails_is_not_left_half_done(mac: Mac) -> None:
    mac.pool("ensure", *PHONE)
    mac.change(fail=["status_bar " + str(mac.device("Shop iPhone")["udid"]) + " override"])
    result: subprocess.CompletedProcess[str] = mac.pool("run", *PHONE, "--appearance", "dark", "--time", "9:41", "--", "touch", str(mac.folder / "ran"))
    assert result.returncode == 69
    assert not (mac.folder / "ran").exists()
    after: dict[str, object] = mac.device("Shop iPhone")
    assert (after["state"], after["settings"]) == ("Shutdown", {"appearance": "light"})


def test_what_could_not_be_put_back_is_done_by_the_next_job(mac: Mac) -> None:
    mac.pool("run", *PHONE, "--keep-booted", "--", "true")
    udid: object = mac.device("Shop iPhone")["udid"]
    mac.change(fail=[f"ui {udid} appearance light"])
    result: subprocess.CompletedProcess[str] = mac.pool("run", *PHONE, "--appearance", "dark", "--", "true")
    assert result.returncode == 0
    assert "Injected failure" in result.stderr
    mac.change(fail=[])
    assert seen(mac.pool("run", *PHONE, "--", "sh", "-c", LOOK))["settings"] == {"appearance": "light"}


@pytest.mark.parametrize(
    "wrong",
    [
        ("run", *PHONE),
        ("run", *PHONE, "--throwaway", "--slots", "2", "--", "true"),
        ("run", *PHONE, "--grant", "photos", "--", "true"),
        ("run", *PHONE, "--wait", "soon", "--", "true"),
        ("run", "--name", "A", "--", "true"),
        ("ensure", *PHONE, "--slots", "0"),
    ],
)
def test_wrong_use_is_exit_2(mac: Mac, wrong: tuple[str, ...]) -> None:
    assert mac.pool(*wrong).returncode == 2


def test_the_script_for_a_real_mac_passes_here_too(mac: Mac, tmp_path: Path) -> None:
    for tool, answer in (("sw_vers", "27.0"), ("xcodebuild", "Xcode 27.0")):
        (tmp_path / "bin" / tool).write_text(f"#!/bin/sh\necho '{answer}'\n", encoding="utf-8")
        (tmp_path / "bin" / tool).chmod(0o755)
    script: Path = Path(__file__).with_name("mac.sh")
    done: subprocess.CompletedProcess[str] = subprocess.run(
        ["bash", str(script)], env={**mac.environment, "PYTHON": sys.executable}, capture_output=True, text=True, timeout=180, check=False
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert "a TV in the dark" in done.stdout and "a watch with its phone" in done.stdout
    assert mac.names() == []
