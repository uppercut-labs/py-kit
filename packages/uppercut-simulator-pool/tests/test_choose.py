"""Which simulator a job gets."""

from __future__ import annotations

import subprocess
from dataclasses import replace
from typing import Final

import pytest

from .conftest import RUNTIME, TYPE, Mac, runtime

PHONE: Final[tuple[str, ...]] = ("--name", "Shop iPhone", "--device", "iPhone 17", "--settle", "0")


def test_ensure_twice_gives_one_simulator(mac: Mac) -> None:
    first: subprocess.CompletedProcess[str] = mac.pool("ensure", *PHONE)
    second: subprocess.CompletedProcess[str] = mac.pool("ensure", *PHONE)
    assert first.returncode == 0, first.stderr
    assert first.stdout == second.stdout == f"{mac.device('Shop iPhone')['udid']} Shop iPhone\n"


def test_the_newest_system_is_chosen_by_number_and_only_if_it_runs_the_model(mac: Mac) -> None:
    mac.pool("ensure", *PHONE)
    assert mac.device("Shop iPhone")["runtime"] == f"{RUNTIME}iOS-26-10"


@pytest.mark.parametrize("model", ["iPhone 17 Pro", "iPhone-17-Pro", "iphone 17 pro", f"{TYPE}iPhone-17-Pro"])
def test_a_model_can_be_written_in_every_usual_way(mac: Mac, model: str) -> None:
    assert mac.pool("ensure", "--name", "A", "--device", model, "--settle", "0").returncode == 0
    assert mac.device("A")["deviceTypeIdentifier"] == f"{TYPE}iPhone-17-Pro"


def test_a_family_gives_its_first_model(mac: Mac) -> None:
    mac.pool("ensure", "--name", "A", "--device", "iPad", "--settle", "0")
    assert mac.device("A")["deviceTypeIdentifier"] == f"{TYPE}iPad-Pro-13-inch-M5"


def test_a_system_made_for_one_new_model_does_not_decide_what_a_family_means(mac: Mac) -> None:
    alone: dict[str, object] = runtime("iOS", "27.2", {"iPhone Fold": "iPhone"}, ending="-iPhone19-4")
    mac.change(runtimes=[alone, runtime("iOS", "27.2", {"iPhone 17": "iPhone", "iPhone 17 Pro": "iPhone"})])
    mac.pool("ensure", "--name", "A", "--device", "iPhone", "--settle", "0")
    assert (mac.device("A")["deviceTypeIdentifier"], mac.device("A")["runtime"]) == (f"{TYPE}iPhone-17", f"{RUNTIME}iOS-27-2")
    mac.pool("ensure", "--name", "B", "--device", "iPhone Fold", "--settle", "0")
    assert mac.device("B")["runtime"] == f"{RUNTIME}iOS-27-2-iPhone19-4"


def test_a_version_is_kept_to(mac: Mac) -> None:
    mac.pool("ensure", *PHONE, "--runtime", "26.9")
    assert mac.device("Shop iPhone")["runtime"] == f"{RUNTIME}iOS-26-9"
    other: subprocess.CompletedProcess[str] = mac.pool("ensure", *PHONE, "--runtime", "26.10")
    assert other.returncode == 69
    assert "has iOS 26.9, not 26.10" in other.stderr


def test_what_is_not_installed_is_named(mac: Mac) -> None:
    missing: subprocess.CompletedProcess[str] = mac.pool("ensure", *PHONE, "--runtime", "25")
    assert missing.returncode == 69
    assert "no installed system runs iPhone 17 on 25. Installed: iOS 27.1, iOS 26.10, iOS 26.9" in missing.stderr


def test_a_partial_list_does_not_make_a_second_one(mac: Mac) -> None:
    udid: str = mac.add("Shop iPhone")
    mac.change(hidden_lists=2)
    found: subprocess.CompletedProcess[str] = mac.pool("ensure", "--name", "Shop iPhone", "--device", "iPhone 17", "--settle", "20s")
    assert found.stdout == f"{udid} Shop iPhone\n", found.stderr
    assert "create" not in mac.calls()


def test_two_with_one_name_are_refused(mac: Mac) -> None:
    mac.add("Shop iPhone")
    mac.add("Shop iPhone", udid="0B1C2D3E-0000-4000-8000-000000000002")
    refused: subprocess.CompletedProcess[str] = mac.pool("run", *PHONE, "--", "true")
    assert refused.returncode == 69
    assert "000000000001" in refused.stderr
    assert "000000000002" in refused.stderr
    assert "bootstatus" not in mac.calls()


def test_another_model_with_the_name_is_refused(mac: Mac) -> None:
    mac.add("Shop iPhone", model="iPhone-17-Pro")
    refused: subprocess.CompletedProcess[str] = mac.pool("run", *PHONE, "--", "true")
    assert refused.returncode == 69
    assert "is iPhone 17 Pro, not iPhone 17" in refused.stderr


def test_after_a_system_was_removed_the_pools_own_simulator_is_replaced(mac: Mac) -> None:
    mac.pool("ensure", *PHONE)
    old: object = mac.device("Shop iPhone")["udid"]
    mac.change(runtimes=[runtime("iOS", "28.0", {"iPhone 17": "iPhone"})])
    assert mac.pool("ensure", *PHONE).returncode == 0
    assert mac.device("Shop iPhone")["udid"] != old


@pytest.mark.parametrize("used_before", [False, True])
def test_after_a_system_was_removed_a_simulator_made_by_hand_stays(mac: Mac, used_before: bool) -> None:
    mac.add("Shop iPhone", system="iOS-26-9")
    if used_before:
        assert mac.pool("run", *PHONE, "--", "true").returncode == 0
    mac.change(runtimes=[runtime("iOS", "28.0", {"iPhone 17": "iPhone"})])
    assert mac.pool("ensure", *PHONE).returncode == 0
    assert mac.names() == ["Shop iPhone", "Shop iPhone"]


def test_no_xcode_is_exit_69(mac: Mac) -> None:
    without: subprocess.CompletedProcess[str] = replace(mac, environment={**mac.environment, "PATH": "/nonexistent"}).pool("ensure", *PHONE)
    assert without.returncode == 69
    assert "needs a Mac with Xcode" in without.stderr
