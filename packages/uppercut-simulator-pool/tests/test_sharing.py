"""Two jobs on one Mac never have the same simulator, also when one of them dies."""

from __future__ import annotations

import os
import signal
import subprocess
import time
from pathlib import Path
from typing import Final

import pytest

from .conftest import Mac, wait_for

PHONE: Final[tuple[str, ...]] = ("--name", "Shop iPhone", "--device", "iPhone 17", "--settle", "0")
# Fails when another job is using the same simulator at this moment.
ALONE: Final[str] = 'mkdir "$FAKE_SIMCTL/busy-$SIMULATOR_UDID" || exit 9; sleep 0.2; rmdir "$FAKE_SIMCTL/busy-$SIMULATOR_UDID"'


def test_eight_jobs_share_two_simulators_without_meeting(mac: Mac) -> None:
    jobs: list[subprocess.Popen[str]] = [mac.start("run", *PHONE, "--slots", "2", "--", "sh", "-c", ALONE) for _ in range(8)]
    ended: list[tuple[int, str]] = [(job.wait(timeout=60), job.communicate()[1]) for job in jobs]
    assert [code for code, _ in ended] == [0] * 8, ended
    assert sorted(str(name) for name in mac.names()) == ["Shop iPhone", "Shop iPhone 2"]


def test_wait_gives_up_and_says_who_has_it(mac: Mac) -> None:
    holder: subprocess.Popen[str] = mac.start("run", *PHONE, "--owner", "agent 1", "--", "sh", "-c", 'touch "$FAKE_SIMCTL/started"; sleep 30')
    wait_for((mac.folder / "started").exists, "the first job starts")
    late: subprocess.CompletedProcess[str] = mac.pool("run", *PHONE, "--wait", "1s", "--", "true")
    assert late.returncode == 75
    assert "Shop iPhone is with agent 1: sh -c" in late.stderr
    assert "in use" in mac.pool("list").stdout
    assert mac.pool("ensure", *PHONE).stdout.endswith(" Shop iPhone\n")
    holder.terminate()
    assert holder.wait(timeout=30) == 143
    assert mac.pool("list").stdout.startswith("free")


def test_asking_again_inside_a_job_is_refused_instead_of_waiting_for_ever(mac: Mac) -> None:
    inner: str = f"python3 -m uppercut_simulator_pool run {' '.join(repr(word) for word in PHONE)} -- true"
    nested: subprocess.CompletedProcess[str] = mac.pool("run", *PHONE, "--", "sh", "-c", inner)
    assert nested.returncode == 69
    assert "use $SIMULATOR_UDID instead" in nested.stderr


@pytest.mark.parametrize(("number", "code"), [(signal.SIGTERM, 143), (signal.SIGINT, 130), (signal.SIGHUP, 129)])
def test_a_signal_ends_the_command_and_puts_it_back(mac: Mac, number: signal.Signals, code: int) -> None:
    script: str = 'trap "touch $FAKE_SIMCTL/told; exit 0" INT TERM HUP; touch "$FAKE_SIMCTL/started"; while :; do sleep 0.05; done'
    job: subprocess.Popen[str] = mac.start("run", *PHONE, "--appearance", "dark", "--", "sh", "-c", script)
    wait_for((mac.folder / "started").exists, "the job starts")
    job.send_signal(number)
    assert job.wait(timeout=30) == code
    assert (mac.folder / "told").exists()
    after: dict[str, object] = mac.device("Shop iPhone")
    assert (after["state"], after["settings"]) == ("Shutdown", {"appearance": "light"})


def test_a_signal_while_it_boots_puts_it_back(mac: Mac) -> None:
    mac.change(boot_seconds=1)
    job: subprocess.Popen[str] = mac.start("run", *PHONE, "--", "true")
    wait_for(lambda: "bootstatus" in mac.calls(), "the boot starts")
    job.terminate()
    assert job.wait(timeout=30) == 143
    assert mac.device("Shop iPhone")["state"] == "Shutdown"


def test_what_a_command_leaves_running_is_ended_before_the_next_job(mac: Mac) -> None:
    left: str = '(while :; do date > "$FAKE_SIMCTL/recording"; sleep 0.05; done) & sleep 0.3'
    assert mac.pool("run", *PHONE, "--", "sh", "-c", left).returncode == 0
    recording: Path = mac.folder / "recording"
    recording.unlink()
    time.sleep(0.3)
    assert not recording.exists()


def kill_pool(mac: Mac, *extra: str) -> int:
    """Starts a job, ends the pool with kill -9, and gives the process id of the command that goes on."""
    script: str = 'echo $$ > "$FAKE_SIMCTL/pid.part"; mv "$FAKE_SIMCTL/pid.part" "$FAKE_SIMCTL/pid"; exec sleep 60'
    job: subprocess.Popen[str] = mac.start("run", *PHONE, "--owner", "agent 1", *extra, "--", "sh", "-c", script)
    wait_for((mac.folder / "pid").exists, "the job starts")
    job.kill()
    job.wait(timeout=10)
    return int((mac.folder / "pid").read_text(encoding="utf-8"))


def test_after_kill_9_the_simulator_stays_taken_while_the_command_lives(mac: Mac) -> None:
    command: int = kill_pool(mac, "--appearance", "dark", "--time", "9:41")
    assert mac.pool("run", *PHONE, "--wait", "1s", "--", "true").returncode == 75
    os.kill(command, signal.SIGKILL)
    after: subprocess.CompletedProcess[str] = mac.pool("run", *PHONE, "--wait", "10s", "--", "true")
    assert after.returncode == 0, after.stderr
    assert "left as it was by agent 1" in after.stderr
    assert mac.device("Shop iPhone")["settings"] == {"appearance": "light"}
    assert mac.device("Shop iPhone")["state"] == "Shutdown"


def test_the_next_job_of_any_name_puts_it_back(mac: Mac) -> None:
    os.kill(kill_pool(mac, "--appearance", "dark"), signal.SIGKILL)
    assert mac.pool("run", "--name", "Other", "--device", "iPad", "--settle", "0", "--", "true").returncode == 0
    after: dict[str, object] = mac.device("Shop iPhone")
    assert (after["state"], after["settings"]) == ("Shutdown", {"appearance": "light"})


def test_after_a_restart_of_the_mac_it_is_put_back_before_its_next_use(mac: Mac) -> None:
    os.kill(kill_pool(mac, "--appearance", "dark"), signal.SIGKILL)
    mac.change(devices=[{**mac.device("Shop iPhone"), "state": "Shutdown"}])
    assert mac.pool("clean").returncode == 0
    assert mac.device("Shop iPhone")["settings"] == {"appearance": "dark"}
    assert "left over" in mac.pool("list").stdout
    assert mac.pool("run", *PHONE, "--", "true").returncode == 0
    after: dict[str, object] = mac.device("Shop iPhone")
    assert (after["state"], after["settings"]) == ("Shutdown", {"appearance": "light"})


def test_a_throwaway_of_a_dead_job_is_deleted_by_the_next(mac: Mac, tmp_path: Path) -> None:
    os.kill(kill_pool(mac, "--throwaway"), signal.SIGKILL)
    assert len(mac.names()) == 1
    assert mac.pool("clean").returncode == 0
    assert mac.names() == []
    assert list((tmp_path / "pool").iterdir()) == []


def test_a_watch_does_not_take_a_phone_that_another_job_has(mac: Mac) -> None:
    holder: subprocess.Popen[str] = mac.start("run", *PHONE, "--", "sh", "-c", 'touch "$FAKE_SIMCTL/started"; sleep 30')
    wait_for((mac.folder / "started").exists, "the phone's job starts")
    watch: tuple[str, ...] = ("--name", "Shop Watch", "--device", "Apple Watch", "--phone", "Shop iPhone=iPhone 17", "--settle", "0")
    assert mac.pool("run", *watch, "--wait", "1s", "--", "true").returncode == 75
    assert mac.pool("run", *watch, "--slots", "2", "--wait", "5s", "--", "true").returncode == 0
    assert sorted(str(name) for name in mac.names()) == ["Shop Watch 2", "Shop iPhone", "Shop iPhone 2"]
    holder.terminate()
    holder.wait(timeout=30)


def test_a_throwaway_of_a_job_that_died_while_it_was_made_is_deleted_too(mac: Mac) -> None:
    mac.change(create_seconds=1)
    job: subprocess.Popen[str] = mac.start("run", *PHONE, "--throwaway", "--", "true")
    wait_for(lambda: "create" in mac.calls(), "simctl makes it")
    job.kill()
    job.wait(timeout=10)
    wait_for(lambda: len(mac.names()) == 1, "simctl has made it")
    assert mac.pool("clean").returncode == 0
    assert mac.names() == []
