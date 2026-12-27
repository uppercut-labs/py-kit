"""Which phone is meant, when adb knows several, or none, or an unready one."""

from __future__ import annotations

import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest
from uppercut_android_device import Phone, PhoneError, PhoneLost, PhoneNotFound, connect
from uppercut_android_device.adb import Listed, find_adb, parse_devices

from .conftest import APP, MODEL, SmallAdb, StandIn
from .stand_in.adb_program import Known
from .stand_in.adbd import PhoneDaemon


def known(stand_in: StandIn, serial: str, state: str = "device") -> Known:
    return {**stand_in.known(), "serial": serial, "state": state}


def test_the_only_phone_needs_no_name(small_adb: SmallAdb, stand_in: StandIn) -> None:
    small_adb.write({"phones": [known(stand_in, "A1")], "reachable": {}, "announced": {}})
    assert connect(APP, adb=small_adb.program).serial == "A1"


def test_the_ready_one_is_not_taken_for_the_one_that_is_not(
    small_adb: SmallAdb, stand_in: StandIn
) -> None:
    waiting: Known = known(stand_in, "NEW", "unauthorized")
    small_adb.write({"phones": [waiting, known(stand_in, "A1")], "reachable": {}, "announced": {}})
    with pytest.raises(PhoneNotFound, match=r"2 phones are connected and 1 ready.*NEW.*A1"):
        connect(APP, adb=small_adb.program)


def test_never_simply_the_first_of_two(small_adb: SmallAdb, stand_in: StandIn) -> None:
    phones: list[Known] = [known(stand_in, "A1"), known(stand_in, "B2")]
    small_adb.write({"phones": phones, "reachable": {}, "announced": {}})
    with pytest.raises(PhoneNotFound, match=r"2 phones are connected and 2 ready.*A1.*B2"):
        connect(APP, adb=small_adb.program)
    assert connect(APP, serial="B2", adb=small_adb.program).serial == "B2"


def test_no_phone_and_an_unready_one(small_adb: SmallAdb, stand_in: StandIn) -> None:
    with pytest.raises(PhoneNotFound, match="0 phones are connected"):
        connect(APP, adb=small_adb.program)
    with pytest.raises(PhoneNotFound, match="A1 is not connected"):
        connect(APP, serial="A1", adb=small_adb.program)
    phones: list[Known] = [known(stand_in, "A1", "unauthorized")]
    small_adb.write({"phones": phones, "reachable": {}, "announced": {}})
    with pytest.raises(PhoneNotFound, match="allow this computer"):
        connect(APP, serial="A1", adb=small_adb.program)


def test_another_phone_at_the_same_address(small_adb: SmallAdb, stand_in: StandIn) -> None:
    phones: list[Known] = [known(stand_in, "A1")]
    small_adb.write({"phones": phones, "reachable": {}, "announced": {}})
    with pytest.raises(PhoneNotFound, match=f"is a '{MODEL}', not a 'Pixel 9'"):
        connect(APP, model="Pixel 9", adb=small_adb.program)
    assert stand_in.calls == []


def test_an_address_is_connected(small_adb: SmallAdb, stand_in: StandIn) -> None:
    address: str = "192.0.2.7:40123"
    small_adb.write(
        {"phones": [], "reachable": {address: known(stand_in, address)}, "announced": {}}
    )
    assert connect(APP, serial=address, adb=small_adb.program).serial == address
    # adb says that it could not connect, and ends with 0 all the same.
    with pytest.raises(PhoneNotFound, match="Connection refused"):
        connect(APP, serial="192.0.2.7:40124", adb=small_adb.program)


def test_the_serial_number_finds_the_phone_on_the_network(
    small_adb: SmallAdb, stand_in: StandIn
) -> None:
    address: str = "192.0.2.7:40123"
    stand_in.write({**stand_in.read(), "number": "R5XX"})
    small_adb.write(
        {
            "phones": [known(stand_in, "TV55")],
            "reachable": {address: known(stand_in, address)},
            "announced": {
                "adb-TV55-aaaaaa": "192.0.2.9:41000",
                "adb-R5XX-bbbbbb": address,
            },
        }
    )
    assert connect(APP, serial="R5XX", adb=small_adb.program).serial == address
    by_name: Known = known(stand_in, "adb-R5XX-bbbbbb._adb-tls-connect._tcp")
    small_adb.write({"phones": [by_name], "reachable": {}, "announced": {}})
    assert connect(APP, serial="R5XX", adb=small_adb.program).serial == by_name["serial"]


def test_an_old_announcement_leads_to_another_phone(small_adb: SmallAdb, stand_in: StandIn) -> None:
    address: str = "192.0.2.7:40123"
    stand_in.write({**stand_in.read(), "number": "TV55"})
    small_adb.write(
        {
            "phones": [],
            "reachable": {address: known(stand_in, address)},
            "announced": {"adb-R5XX-bbbbbb": address},
        }
    )
    with pytest.raises(PhoneNotFound, match=f"at {address} is TV55, not R5XX"):
        connect(APP, serial="R5XX", adb=small_adb.program)
    assert stand_in.calls == []


def test_a_package_name_that_is_shell_text(small_adb: SmallAdb, stand_in: StandIn) -> None:
    phones: list[Known] = [known(stand_in, "A1")]
    small_adb.write({"phones": phones, "reachable": {}, "announced": {}})
    for name in ("com.example; reboot", "notes", "com.example.\u00e9", ""):
        with pytest.raises(ValueError, match="not the name of an app"):
            connect(name, adb=small_adb.program)


def test_reads_every_form_of_the_list() -> None:
    text: str = (
        "* daemon started successfully\n"
        "List of devices attached\n"
        "R5XX                   device usb:1-1 product:p3q model:SM_X100 device:p3q transport_id:3\n"
        "emulator-5554\toffline\n"
        "0123456789ABCDEF       no permissions (missing udev rules); see [http://x]\n\n"
    )
    assert parse_devices(text) == (
        Listed("R5XX", "device", "SM_X100"),
        Listed("emulator-5554", "offline", ""),
        Listed("0123456789ABCDEF", "no", ""),
    )


def test_finds_adb(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("ANDROID_SDK_ROOT", raising=False)
    monkeypatch.setenv("ANDROID_HOME", str(tmp_path / "sdk"))
    with pytest.raises(PhoneError, match="adb was not found"):
        find_adb()
    program: Path = tmp_path / "sdk" / "platform-tools" / "adb"
    program.parent.mkdir(parents=True)
    program.touch()
    assert find_adb() == program
    with pytest.raises(PhoneError, match="there is no adb at"):
        connect(APP, adb=tmp_path / "nothing")


@pytest.fixture
def daemon(stand_in: StandIn) -> Iterator[PhoneDaemon]:
    opened: PhoneDaemon = PhoneDaemon(MODEL, stand_in.run_shell)
    yield opened
    opened.close()


def test_the_real_adb_loses_the_phone(real_adb: Path, daemon: PhoneDaemon) -> None:
    phone: Phone = connect(APP, serial=f"127.0.0.1:{daemon.port}", adb=real_adb)
    assert phone.state().is_awake
    daemon.close()
    with pytest.raises(PhoneLost):
        phone.state()
    with pytest.raises(PhoneNotFound):
        connect(APP, serial=f"127.0.0.1:{daemon.port}", adb=real_adb)


def test_the_real_adb_with_two_phones(
    real_adb: Path, daemon: PhoneDaemon, stand_in: StandIn, tmp_path: Path
) -> None:
    other: StandIn = StandIn(tmp_path / "other", model="TV 55")
    second: PhoneDaemon = PhoneDaemon("TV 55", other.run_shell)
    try:
        for port in (daemon.port, second.port):
            subprocess.run([real_adb, "connect", f"127.0.0.1:{port}"], check=True, timeout=30)
        with pytest.raises(PhoneNotFound, match="2 phones are connected"):
            connect(APP, adb=real_adb)
        # adb writes the model without its space, and the phone itself gives it whole.
        phone: Phone = connect(APP, serial=f"127.0.0.1:{second.port}", model="TV 55", adb=real_adb)
        with phone.borrow():
            phone.launch()
    finally:
        second.close()
    assert stand_in.calls == []
    assert other.calls != []
