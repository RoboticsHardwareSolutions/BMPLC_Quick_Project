"""Root pytest fixtures for the BMPLC HIL test suite (user_tests/<name>/testbench/).

Enforces the safety ordering the HIL rig needs:

    io_hub_daemon -> tb_client -> plc_power -> plc

i.e. the io_hub daemon (which alone can hold the stand's RS485 link) must be up
before any coil is read/written, and a PLC's power+USB-enable coils must be asserted
before flashing/connecting RTT to it. Teardown runs in the exact reverse order via
pytest's own yield-fixture finalizer stack, which fires even if a test or another
fixture's setup raised -- no fixture here needs a manual try/except around its own
cleanup.

Two ways to reach a PLC:

    PLC_TYPE=BMPLC_M|BMPLC_XL      HIL stand: the chain above, J-Link and MCU from testbench.toml
    JLINK_SERIAL=... MCU=...       board on the desk (e.g. G0B1): no io_hub, no coils, `plc` only

PLC_BIN flashes the PLC first in both. Tests that need the stand's I/O wiring (io_test, exti_test) skip without
PLC_TYPE; tests that only need RTT (unit_test, usb_bridge_test) use `hil_available()` and run on the desk too.
A plain `pytest` run with no hardware attached just skips instead of touching anything.
"""

from __future__ import annotations

import os
import re
import sys
import time
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

import pytest
from bmlab_toolkit import JLinkProgrammer

REPO_ROOT = Path(__file__).resolve().parent

sys.path.insert(0, str(REPO_ROOT / "testbench" / "io_hub" / "client" / "python"))
from testbench_client import TestbenchClient, TestbenchIpcError, TestbenchLabels, TestbenchRefusedError  # noqa: E402

sys.path.insert(0, str(REPO_ROOT))
from testbench.pyhil.daemon import IoHubDaemon, resolve_daemon_binary  # noqa: E402
from testbench.pyhil.rtt import PlcRtt  # noqa: E402
from testbench.pyhil.jlink import disable_jlink_dialogs  # noqa: E402

# Unattended HIL host: no J-Link DLL windows waiting for a click
disable_jlink_dialogs()

DEFAULT_CONFIG_PATH = REPO_ROOT / "testbench" / "testbench.toml"

# --- Timing constants (placeholders ported from the pre-rewrite HIL framework; not
# re-tuned against this IPC-based rewrite on real hardware -- adjust after a first
# real run if they prove too tight/loose). Centralized here since both this file and
# user_tests/*/testbench/*.py need them. ---
PLC_BOOT_SETTLE_S = 3.0  # after asserting PWR_PLC_<T>/USB_PLC_<T>, before flashing/RTT
COIL_SETTLE_S = 0.3  # after writing a bench-driven input coil, before reading the PLC
BIT_POLL_TIMEOUT_S = 2.0  # waiting for a bench-read input bit to reflect a PLC-driven OUT/KEY
BIT_POLL_INTERVAL_S = 0.15
RTT_READY_RETRIES = 3
RTT_READY_TIMEOUT_S = 10.0
RTT_READY_RETRY_DELAY_S = 2.0
RTT_LATE_LOG_S = 1.0  # after the CLI answered, for boot log lines still on their way
COIL_WRITE_TIMEOUT_S = 20.0  # how long set_coils() keeps retrying a write the daemon refuses, see there
COIL_WRITE_RETRY_S = 0.2  # same cadence as the daemon's poll loop (io.connection.poll_interval_ms)

_PLACEHOLDER_SERIALS = {"", "..."}

_TARGETS = {
    "BMPLC_M": ("plc_m", "M"),
    "BMPLC_XL": ("plc_xl", "XL"),
}


@dataclass(frozen=True)
class IoConfig:
    plc_type: str  # "BMPLC_M" | "BMPLC_XL", "" for a board on the desk
    target_key: str  # "plc_m" | "plc_xl" -- key into testbench.toml [targets.*], "" on the desk
    short: str  # "M" | "XL" -- label suffix, e.g. PLC_<short>_IN0, "" on the desk
    serial: int  # J-Link serial number
    mcu: str
    config_path: Path
    bin_path: Path | None
    no_power: bool
    stand: bool  # True: HIL stand (io_hub powers the PLC), False: board on the desk, J-Link only


def hil_available() -> bool:
    """A PLC to test: the HIL stand (PLC_TYPE) or a board on the desk (JLINK_SERIAL + MCU)."""
    return bool(os.environ.get("PLC_TYPE") or (os.environ.get("JLINK_SERIAL") and os.environ.get("MCU")))


def _env_truthy(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def _pins_for(labels: TestbenchLabels, short: str, kind: str) -> list[int]:
    """PLC_<short>_<kind><n> label names -> sorted list of n.

    `kind` is "IN" (bench-driven, in labels.output_addr) or "OUT"/"KEY" (bench-read,
    in labels.input_bit). Deriving pins from testbench.toml rather than hardcoding
    range(5) means new wiring is picked up automatically -- shared between this
    file's own `plc` fixture teardown and user_tests/*/testbench/*.py's collection-time
    parametrization.
    """
    source = labels.output_addr if kind == "IN" else labels.input_bit
    pattern = re.compile(rf"^PLC_{re.escape(short)}_{kind}(\d+)$")
    pins = set()
    for name in source:
        m = pattern.match(name)
        if m:
            pins.add(int(m.group(1)))
    return sorted(pins)


@pytest.fixture(scope="session")
def io_config() -> IoConfig:
    plc_type = os.environ.get("PLC_TYPE")
    bin_env = os.environ.get("PLC_BIN")
    bin_path = Path(bin_env) if bin_env else None
    config_path = Path(os.environ.get("TESTBENCH_CONFIG", DEFAULT_CONFIG_PATH))

    if not plc_type:
        # Board on the desk: no io_hub, no power coils, the J-Link and MCU come from the environment
        serial_str, mcu = os.environ.get("JLINK_SERIAL"), os.environ.get("MCU")
        if not (serial_str and mcu):
            pytest.fail(
                "HIL tests need hardware: set PLC_TYPE=BMPLC_M or BMPLC_XL (HIL stand), or JLINK_SERIAL and MCU "
                "(board on the desk)"
            )
        try:
            serial = int(serial_str, 10)
        except ValueError:
            pytest.fail(f"JLINK_SERIAL={serial_str!r} is not an integer")
        return IoConfig(
            plc_type="",
            target_key="",
            short="",
            serial=serial,
            mcu=mcu,
            config_path=config_path,
            bin_path=bin_path,
            no_power=True,
            stand=False,
        )
    if plc_type not in _TARGETS:
        pytest.fail(f"PLC_TYPE={plc_type!r} is not one of {sorted(_TARGETS)}")
    target_key, short = _TARGETS[plc_type]

    with open(config_path, "rb") as f:
        toml = tomllib.load(f)
    target = toml.get("targets", {}).get(target_key, {})

    serial_str = os.environ.get("JLINK_SERIAL") or str(target.get("jlink_serial", ""))
    if serial_str in _PLACEHOLDER_SERIALS:
        pytest.fail(
            f"no usable J-Link serial for {target_key}: set JLINK_SERIAL, or fill in "
            f"testbench.toml's [targets.{target_key}].jlink_serial (currently {serial_str!r})"
        )
    try:
        serial = int(serial_str, 10)
    except ValueError:
        pytest.fail(f"JLINK_SERIAL/[targets.{target_key}].jlink_serial={serial_str!r} is not an integer")

    mcu = os.environ.get("MCU") or target.get("mcu")
    if not mcu:
        pytest.fail(f"no MCU name for {target_key}: set MCU, or fill in testbench.toml's [targets.{target_key}].mcu")

    return IoConfig(
        plc_type=plc_type,
        target_key=target_key,
        short=short,
        serial=serial,
        mcu=mcu,
        config_path=config_path,
        bin_path=bin_path,
        no_power=_env_truthy("PLC_NO_POWER"),
        stand=True,
    )


@pytest.fixture(scope="session")
def io_hub_daemon(io_config: IoConfig, request: pytest.FixtureRequest) -> Iterator[IoHubDaemon | None]:
    # A daemon is usually already running: `task testbench:up` starts the project's
    # build of it once for every pytest session of a run (test:runit, test:pytest, a
    # whole test:matrix) instead of once per session, and one may also linger from a
    # session that crashed before teardown. ping() is the one call documented to never
    # raise, so it's the correct probe for "is anything actually answering" as opposed
    # to "does a stale socket file exist." Reuse it rather than spawning a second
    # instance, since only one process may ever hold the stand's serial port at a time.
    # Only resolve/spawn a binary when we actually need one -- a reused daemon shouldn't
    # require a local build artifact to exist.
    already_up = _ping_once()

    daemon = None
    if not already_up:
        daemon = IoHubDaemon(resolve_daemon_binary(), io_config.config_path)
        daemon.start(ping=_ping_once)
    request.config.stash[_IO_HUB_DAEMON] = daemon
    try:
        yield daemon
    finally:
        if daemon is not None:
            daemon.stop()


def _ping_once() -> bool:
    client = TestbenchClient()
    try:
        return client.ping()
    finally:
        client.close()


@pytest.fixture(scope="session")
def tb_client(io_hub_daemon: IoHubDaemon) -> Iterator[TestbenchClient]:
    client = TestbenchClient()
    assert client.ping(), "testbench daemon did not come up on the IPC socket"
    yield client
    client.close()


@pytest.fixture(scope="session")
def tb_labels(io_config: IoConfig) -> TestbenchLabels:
    return TestbenchLabels.load(io_config.config_path)


def set_coils(tb_client: TestbenchClient, tb_labels: TestbenchLabels, assignments: dict) -> None:
    """Write bench coils ({"LABEL": bool, ...}), waiting out a daemon that refuses the write.

    The one way to write coils from a test -- plc_power and the io/exti/usb_bridge tests
    all go through here. The daemon answers ping() as soon as its IPC socket is up, which
    is before its first Modbus poll cycle has reached the stand's I/O, and it refuses
    set_coils_mask() for as long as its last output write didn't reach the bus
    (TestbenchRefusedError) -- so the first coil write after a daemon started (by
    `task testbench:up`, or by io_hub_daemon when none was running) lands on one that is
    up but not ready yet, and a write that coincides with one failed poll cycle is
    refused on a perfectly healthy stand. A refused write applies nothing, so it is
    simply retried. A stand whose link is still down COIL_WRITE_TIMEOUT_S later is broken
    for the whole session (longer than the daemon's own recovery: it reopens the port
    after 5 failed cycles of up to 2 x the 1.5s Modbus timeout each), so the run stops
    with one message carrying the daemon's poll counters -- get_status() is never gated
    on Modbus health -- rather than timing out once per test."""
    mask, value = tb_labels.build_coil_request(assignments)
    deadline = time.monotonic() + COIL_WRITE_TIMEOUT_S
    while True:
        try:
            tb_client.set_coils_mask(mask, value)
            return
        except TestbenchRefusedError as e:
            if time.monotonic() < deadline:
                time.sleep(COIL_WRITE_RETRY_S)
                continue
            try:
                status = tb_client.get_status()
            except TestbenchIpcError as unreachable:
                status = f"unreachable: {unreachable}"
            pytest.exit(
                f"testbench daemon refused the coil write {assignments} for {COIL_WRITE_TIMEOUT_S}s: "
                f"its Modbus output link to the stand's I/O is down ({e}; daemon status: {status})",
                returncode=1,
            )


@pytest.fixture(scope="module")
def plc_power(io_config: IoConfig, request: pytest.FixtureRequest) -> Iterator[None]:
    if not io_config.stand:
        # Board on the desk: powered and connected by hand, no io_hub
        yield
        return

    tb_client = request.getfixturevalue("tb_client")
    tb_labels = request.getfixturevalue("tb_labels")
    pwr, usb = f"PWR_PLC_{io_config.short}", f"USB_PLC_{io_config.short}"

    if not io_config.no_power:
        set_coils(tb_client, tb_labels, {pwr: True, usb: True})
        time.sleep(PLC_BOOT_SETTLE_S)

    try:
        yield
    finally:
        if not io_config.no_power:
            set_coils(tb_client, tb_labels, {pwr: False, usb: False})


# Set once the first `plc` of a session has flashed PLC_BIN, see the fixture.
_firmware_flashed = False


@pytest.fixture(scope="module")
def plc(io_config: IoConfig, plc_power: None, request: pytest.FixtureRequest) -> Iterator[PlcRtt]:
    """RTT to the PLC, ready when its CLI answers '?'. Flashed with PLC_BIN when set -- once
    per session, by the first module that asks: the image doesn't change in between, and
    every later module still starts from a clean board (plc_power's power cycle, then
    start_rtt()'s reset), so re-flashing it per module only added its seconds each time.

    Works on the HIL stand and with a board on the desk: '?' is answered by every firmware, unlike 'io' which only
    boards with RHS_BSP_IO have."""
    global _firmware_flashed
    tb_labels = request.getfixturevalue("tb_labels") if io_config.stand else None
    programmer = JLinkProgrammer(serial=io_config.serial)

    try:
        if io_config.bin_path is not None and not _firmware_flashed:
            assert programmer.flash(str(io_config.bin_path), mcu=io_config.mcu), (
                f"flashing {io_config.bin_path} to {io_config.mcu} (serial {io_config.serial}) failed"
            )
            _firmware_flashed = True

        assert programmer.start_rtt(mcu=io_config.mcu, reset=True), (
            f"RTT start failed for {io_config.mcu} (serial {io_config.serial})"
        )
        rtt = PlcRtt(programmer)

        # The boot log comes first (XL brings its network up for a while): wait until the CLI answers
        last = ""
        for _ in range(RTT_READY_RETRIES):
            last = rtt.run_until("?", "Available commands", timeout=RTT_READY_TIMEOUT_S)
            if "Available commands" in last:
                break
            time.sleep(RTT_READY_RETRY_DELAY_S)
        else:
            pytest.fail(
                f"PLC did not respond to '?' over RTT (serial={io_config.serial} mcu={io_config.mcu}).\n"
                f"Last output:\n{last}"
            )
        time.sleep(RTT_LATE_LOG_S)
        rtt.run("")  # drop late boot log lines, so they do not end up in the first test's answer
    except BaseException:
        # Covers pytest.fail()'s Failed too (a BaseException, not Exception) --
        # without this, a setup failure above leaks the JLink connection, which then
        # blocks the next module/retry in the same session from connecting to it.
        programmer.stop_rtt()
        programmer.disconnect_target()
        raise

    try:
        yield rtt
    finally:
        # Ten RTT round trips to clear OUT/KEY: only worth it where the PLC stays
        # powered after this (desk, or PLC_NO_POWER) -- on a power-switched stand
        # plc_power's teardown, right after this one, resets every pin anyway.
        if tb_labels is not None and io_config.no_power:
            for n in _pins_for(tb_labels, io_config.short, "OUT"):
                try:
                    rtt.set_out(n, False)
                except Exception:
                    pass
            for n in _pins_for(tb_labels, io_config.short, "KEY"):
                try:
                    rtt.set_key(n, False)
                except Exception:
                    pass
        programmer.stop_rtt()
        programmer.disconnect_target()


# The daemon this session spawned (None when it reused a running one), for the summary hook.
_IO_HUB_DAEMON = pytest.StashKey()


@pytest.hookimpl(trylast=True)
def pytest_terminal_summary(terminalreporter) -> None:
    # For a daemon this session spawned: its own log (the temp file is gone by now) is the
    # only record of *why* it refused coil writes -- failed poll cycles, a dropped serial
    # port. Printed even for a passing session: a few "ERR" cycles right after start are
    # what a coil write had to wait out. A daemon started by `task testbench:up` keeps its
    # own log instead (/tmp/testbench.log, tailed by hil.yml at the end of each job).
    daemon = terminalreporter.config.stash.get(_IO_HUB_DAEMON, None)
    if daemon is None or not daemon.problem_lines:
        return
    terminalreporter.section("testbench daemon: trouble lines from its log")
    for line in daemon.problem_lines:
        terminalreporter.write_line(line)
