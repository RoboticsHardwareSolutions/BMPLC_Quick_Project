"""HIL end-to-end test of usb_bridge, serial targets (RS232/RS485/RS422) in Bridge mode -- the production
`usb <target> bridge` CLI (usb_bridge_cli.c), NOT usb_bridge_echo. Needs the HIL stand's bench adapters
([iface.rs232]/[iface.rs485]/[iface.rs422], testbench/testbench.toml) -- the only way to exercise the
physical side of the bridge, same reasoning as test_usb_bridge_can_bridge.py for CAN.

Bridge mode is a pure pass-through in both directions (usb_bridge_i.h's has_app() is false for this mode,
so there is no echo -- compare against test_usb_bridge_serial_both.py for the Both/BridgeApp routing that
layers an echo on top of this same pass-through). Unlike CAN/Eth, usb_bridge's counters for RS232/RS485/
RS422 are bytes, not frames (usb_bridge.h's UsbBridgeState doc comment).

RS422 only exists on BMPLC_M (rhs_hal_serial.h's RHSHalSerialId doc comment) -- usb_bridge_serial.c's
serial_unsupported() rejects it on every other board before rhs_hal_serial_init() would otherwise
rhs_crash() the board; this file skips it there instead (_skip_if_channel_unsupported()), same pattern as
serial_hal_test's test_serial_hal.py.

    PLC_TYPE=BMPLC_M PLC_BIN=... uv run pytest user_tests/usb_bridge_test/testbench/test_usb_bridge_serial_bridge.py -v
"""

from __future__ import annotations

import os
import re
import time
from typing import Iterator

import pytest

import usb_bridge_hw as hw

serial = pytest.importorskip("serial")

pytestmark = [hw.requires_hw, pytest.mark.profile_usb]

BAUD = 9600
RX_TIMEOUT_S = 2.0
BURST_COUNT = 64

_UNSUPPORTED_CHANNELS_BY_PLC = {
    "BMPLC_XL": ("rs422",),
}


def _skip_if_channel_unsupported(channel: str) -> None:
    plc_type = os.environ.get("PLC_TYPE")
    if channel in _UNSUPPORTED_CHANNELS_BY_PLC.get(plc_type, ()):
        pytest.skip(f"{channel} does not exist on {plc_type}")


def read_exactly(ser, count: int, timeout: float) -> bytes:
    data = bytearray()
    deadline = time.monotonic() + timeout
    while len(data) < count and time.monotonic() < deadline:
        data += ser.read(count - len(data))
    return bytes(data)


def counter(count: int) -> bytes:
    return bytes(i & 0xFF for i in range(count))


@pytest.fixture(params=["rs232", "rs485", "rs422"])
def channel(request: pytest.FixtureRequest) -> str:
    _skip_if_channel_unsupported(request.param)
    return request.param


@pytest.fixture
def bench_port(channel: str, tb_client) -> str:
    path = hw.BENCH_PORT_BY_CHANNEL[channel](tb_client)
    if path is None:
        pytest.skip(f"bench [iface.{channel}] adapter not present")
    return path


@pytest.fixture
def bench_serial(bench_port: str) -> Iterator["serial.Serial"]:
    ser = serial.Serial(bench_port, BAUD, timeout=0.1, write_timeout=30)
    ser.reset_input_buffer()
    try:
        yield ser
    finally:
        ser.close()


@pytest.fixture
def bridge_serial(channel: str, plc, io_config, request: pytest.FixtureRequest) -> Iterator[None]:
    """Restarts the production `usb <channel> bridge` CLI for every test -- simpler than sharing one bridge
    across the three parametrized channels, and this file is not the stress/perf one (see
    test_usb_bridge_serial_stress.py for a module-scoped bridge)."""
    hw.bridge_start(plc, channel, "bridge", io_config, request, baud=BAUD)
    try:
        yield
    finally:
        hw.bridge_stop(plc, io_config, request)


@pytest.fixture
def plc_serial(bridge_serial: None) -> Iterator["serial.Serial"]:
    ser = serial.Serial(hw.PORT, BAUD, timeout=0.1, write_timeout=30)
    ser.reset_input_buffer()
    try:
        yield ser
    finally:
        ser.close()


def test_usb_to_device(plc_serial: "serial.Serial", bench_serial: "serial.Serial") -> None:
    data = b"usb->device"
    plc_serial.write(data)
    assert read_exactly(bench_serial, len(data), RX_TIMEOUT_S) == data
    assert read_exactly(plc_serial, 1, 0.3) == b"", "nothing should come back on the USB side"


def test_device_to_usb(plc_serial: "serial.Serial", bench_serial: "serial.Serial") -> None:
    data = b"device->usb"
    bench_serial.write(data)
    assert read_exactly(plc_serial, len(data), RX_TIMEOUT_S) == data
    assert read_exactly(bench_serial, 1, 0.3) == b"", "nothing should come back on the device side"


def test_bidirectional_burst(channel: str, plc_serial: "serial.Serial", bench_serial: "serial.Serial") -> None:
    """Distinguishable payloads (ascending vs. descending counters) so a mixup between directions would
    show up as a content mismatch, not just a length mismatch.

    RS232/RS422 fire both directions at once: they are full-duplex (separate TX/RX lines), so genuine
    simultaneity is a valid thing to test. RS485 is physically half-duplex (DE pin) -- confirmed on real
    hardware that firing both directions at once corrupts the RS485 case (both ends drive the shared
    differential pair at the same time), while RS232/RS422 were unaffected under the exact same test. So
    for RS485 this sequences the two directions instead of pretending it is full-duplex; genuinely
    simultaneous bidirectional RS485 traffic is not a thing any implementation can make correct."""
    sent_usb_to_device = counter(BURST_COUNT)
    sent_device_to_usb = bytes(reversed(sent_usb_to_device))
    if channel == "rs485":
        plc_serial.write(sent_usb_to_device)
        assert read_exactly(bench_serial, len(sent_usb_to_device), RX_TIMEOUT_S) == sent_usb_to_device
        # The DUT's RS485 DE pin releases (TX -> RX) right after the write above completes; confirmed on
        # hardware that the line can glitch a single stray byte onto the DUT's own RX during that
        # transition, landing ahead of sent_device_to_usb below and shifting every byte read off by one.
        # Settle briefly and discard anything that arrived before writing the real payload.
        time.sleep(0.05)
        plc_serial.reset_input_buffer()
        bench_serial.write(sent_device_to_usb)
        assert read_exactly(plc_serial, len(sent_device_to_usb), RX_TIMEOUT_S) == sent_device_to_usb
    else:
        plc_serial.write(sent_usb_to_device)
        bench_serial.write(sent_device_to_usb)
        assert read_exactly(bench_serial, len(sent_usb_to_device), RX_TIMEOUT_S) == sent_usb_to_device
        assert read_exactly(plc_serial, len(sent_device_to_usb), RX_TIMEOUT_S) == sent_device_to_usb


def test_usb_state_counters(plc, plc_serial: "serial.Serial", bench_serial: "serial.Serial") -> None:
    """Secondary sanity check after traffic has moved both ways -- counters are bytes here (not frames, see
    this module's docstring), just check they moved, not exact values."""
    plc_serial.write(b"x")
    read_exactly(bench_serial, 1, RX_TIMEOUT_S)
    bench_serial.write(b"y")
    read_exactly(plc_serial, 1, RX_TIMEOUT_S)

    state = plc.run_until("usb state", "app rx")
    assert "bridge" in state, state
    assert re.search(r"device rx: [1-9]\d*", state), state
    assert re.search(r"device rx: \d+, rx drops: \d+, tx: [1-9]\d*", state), state
    assert re.search(r"usb rx: [1-9]\d*", state), state
    assert re.search(r"usb rx: \d+, tx: [1-9]\d*", state), state
