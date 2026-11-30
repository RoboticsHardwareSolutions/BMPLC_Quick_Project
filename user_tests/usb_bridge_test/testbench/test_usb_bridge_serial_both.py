"""HIL end-to-end test of usb_bridge, serial targets (RS232/RS485/RS422) in Both/BridgeApp mode
(`usb_bridge_echo <target> both`, which registers the same echo callback as the App-mode tests in
test_usb_bridge_serial_app.py while the physical UART is also bridged to USB). Needs the HIL stand's bench
adapters, same as test_usb_bridge_serial_bridge.py. RS422 only exists on BMPLC_M -- skipped elsewhere, see
_skip_if_channel_unsupported().

Routing, confirmed by reading usb_bridge.c/usb_bridge_serial.c/usb_bridge_i.h (deterministic, not a guess):
the echo callback's reply always targets UsbBridgePortUsb, regardless of which side the original bytes
came from -- same rule as test_usb_bridge_can_both.py's CAN routing. Unlike CAN's echo (id+1), the serial
echo does not transform the payload at all, so "the pass-through copy" and "the echo copy" are byte-
IDENTICAL -- there is no marker to tell them apart, and none is needed: the two cases below never need to
distinguish them by content, only by *how many times* and *on which side* the bytes arrive:

  - Bytes written on the USB side (plc_serial) are forwarded unmodified to the device (pass-through, same
    as pure Bridge mode) AND separately echoed back onto USB -- the device side only ever sees the
    pass-through copy once; the USB side (the same connection that wrote) sees only the echo come back.
  - Bytes written on the device side (bench_serial) are forwarded unmodified to USB (pass-through) AND
    separately echoed back onto USB -- so the USB side sees the bytes TWICE in a row (pass-through then
    echo, both identical), while the device side sees nothing extra. This is only a clean "twice in a
    row" for a SINGLE byte: uart_read() (usb_bridge_serial.c) drains its RX stream buffer in whatever
    chunk size happened to accumulate since the last drain (real UART RX ISR timing, not under this
    test's control), and pass-through-writes-then-echoes each chunk it pulls immediately -- a multi-byte
    device write can legitimately interleave as chunk1, echo(chunk1), chunk2, echo(chunk2), ... instead of
    two clean concatenated copies. Confirmed on real hardware (first version of this test used an 18-byte
    payload and failed the exact-concatenation assertion for exactly this reason) -- see
    test_device_originated_pass_through_and_echo's own docstring.

This has never been exercised on real hardware before this change (usb_bridge_echo.c previously only wired
up `can both`; rs232/rs485/rs422 stayed App-only) -- if the pass-through half of these assertions breaks,
test_usb_bridge_serial_bridge.py's pure-Bridge test is the isolated baseline to diff against.
"""

from __future__ import annotations

import os
import time
from typing import Iterator

import pytest

import usb_bridge_hw as hw

serial = pytest.importorskip("serial")

pytestmark = [hw.requires_hw, pytest.mark.profile_usb]

BAUD = 9600
RX_TIMEOUT_S = 2.0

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
def echo_both(channel: str, plc, io_config, request: pytest.FixtureRequest) -> Iterator[None]:
    hw.echo_start_serial_both(plc, channel, io_config, request)
    try:
        yield
    finally:
        hw.echo_stop(plc, io_config, request)


@pytest.fixture
def plc_serial(echo_both: None) -> Iterator["serial.Serial"]:
    ser = serial.Serial(hw.PORT, BAUD, timeout=0.1, write_timeout=30)
    ser.reset_input_buffer()
    try:
        yield ser
    finally:
        ser.close()


def test_usb_originated_pass_through_and_echo(
    plc_serial: "serial.Serial", bench_serial: "serial.Serial"
) -> None:
    data = b"usb originated"
    plc_serial.write(data)

    assert read_exactly(bench_serial, len(data), RX_TIMEOUT_S) == data
    assert read_exactly(bench_serial, 1, 0.3) == b"", "the echo must never reach the device side"

    assert read_exactly(plc_serial, len(data), RX_TIMEOUT_S) == data  # the echo, back on the same connection


def test_device_originated_pass_through_and_echo(
    plc_serial: "serial.Serial", bench_serial: "serial.Serial"
) -> None:
    """A single byte, deliberately -- confirmed on real hardware that a multi-byte device write is NOT
    guaranteed to come back as two clean concatenated copies. uart_read() (usb_bridge_serial.c) drains
    serial->rx_stream in whatever chunk size happened to accumulate since the last drain (anywhere from 1
    byte up, depending on real UART RX ISR timing), and immediately pass-through-writes AND echoes each
    chunk it pulls -- so an N-byte write can legitimately interleave as chunk1, echo(chunk1), chunk2,
    echo(chunk2), ... rather than arriving as pass-through-then-echo of the whole payload. A single byte
    has exactly one possible chunking, so pass-through + echo is unambiguously two copies of it back to
    back."""
    data = b"X"
    bench_serial.write(data)

    # Pass-through and echo are byte-identical (see module docstring) -- both land on the USB side, back
    # to back: read 2x the payload and check it is exactly the data repeated twice.
    got = read_exactly(plc_serial, len(data) * 2, RX_TIMEOUT_S)
    assert got == data + data, f"expected pass-through + echo ({data + data!r}), got {got!r}"

    assert read_exactly(bench_serial, 1, 0.3) == b"", "nothing extra should come back to the device side"
