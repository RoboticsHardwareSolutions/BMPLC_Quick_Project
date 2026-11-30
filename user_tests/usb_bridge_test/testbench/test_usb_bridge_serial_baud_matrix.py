"""HIL matrix test for usb_bridge's serial targets: every combination of baud rate x mode x channel, the
"all combinations of speeds and modes" requirement this suite exists for. Complements
test_usb_bridge_serial_bridge.py / _both.py (one fixed baud, thorough per-mode routing checks) with a wide,
shallow correctness floor across BAUD_RATES_TO_TEST x {bridge, app, both} x {rs232, rs485, rs422}, plus a
mid-session baud-switch test that goes through the bridge (vs. test_serial_hal.py's raw-HAL version).

RS422 only exists on BMPLC_M -- skipped elsewhere, see _skip_if_channel_unsupported(). App mode never
touches the UART at all (usb_bridge_serial.c's has_device()), so for that mode the baud only affects the
USB CDC virtual line coding seen by the host, never a physical bus -- included anyway for completeness
since "all combinations" was explicit in the request, not because a UART-level regression could show up
there.

Each (baud, mode, channel) case restarts the bridge/echo application from scratch -- this file is a
correctness sweep, not a throughput benchmark (see test_usb_bridge_serial_stress.py for that), so the
restart overhead is an acceptable trade for simplicity and isolation between cases.

    PLC_TYPE=BMPLC_M PLC_BIN=... uv run pytest user_tests/usb_bridge_test/testbench/test_usb_bridge_serial_baud_matrix.py -v
"""

from __future__ import annotations

import os
import time

import pytest

import usb_bridge_hw as hw

serial = pytest.importorskip("serial")

pytestmark = [hw.requires_hw, pytest.mark.profile_usb]

# Same list serial_hal_test's test_serial_hal.py uses for the raw rhs_hal_serial HAL -- keeping the two
# identical lets a baud-related regression be diffed between the HAL layer and this (usb_bridge) layer.
BAUD_RATES_TO_TEST = [9600, 38400, 115200, 230400]
MODES = ["bridge", "app", "both"]
CHANNELS = ["rs232", "rs485", "rs422"]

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


def _start(plc, channel: str, mode: str, baud: int, io_config, request: pytest.FixtureRequest) -> None:
    if mode == "app":
        hw.echo_start(plc, channel, io_config, request)
    elif mode == "both":
        hw.echo_start_serial_both(plc, channel, io_config, request)
    else:
        hw.bridge_start(plc, channel, mode, io_config, request, baud=baud)


def _stop(plc, mode: str, io_config, request: pytest.FixtureRequest) -> None:
    if mode in ("app", "both"):
        hw.echo_stop(plc, io_config, request)
    else:
        hw.bridge_stop(plc, io_config, request)


@pytest.mark.parametrize("channel", CHANNELS)
@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("baud", BAUD_RATES_TO_TEST)
def test_roundtrip_at_baud_and_mode(
    plc, io_config, request: pytest.FixtureRequest, tb_client, baud: int, mode: str, channel: str
) -> None:
    """One round trip each way at a given (baud, mode, channel) -- a correctness floor for the
    combinatorial matrix, not a performance test."""
    _skip_if_channel_unsupported(channel)

    bench_port = None
    if mode != "app":
        bench_port = hw.BENCH_PORT_BY_CHANNEL[channel](tb_client)
        if bench_port is None:
            pytest.skip(f"bench [iface.{channel}] adapter not present")

    _start(plc, channel, mode, baud, io_config, request)
    try:
        plc_serial = serial.Serial(hw.PORT, baud, timeout=0.1, write_timeout=30)
        bench_serial = serial.Serial(bench_port, baud, timeout=0.1, write_timeout=30) if bench_port else None
        try:
            plc_serial.reset_input_buffer()
            if bench_serial:
                bench_serial.reset_input_buffer()

            data_up = b"up"
            plc_serial.write(data_up)
            if mode == "bridge":
                assert read_exactly(bench_serial, len(data_up), RX_TIMEOUT_S) == data_up
            elif mode == "both":
                # Pass-through to the device, plus an identical echo back to the same USB connection --
                # see test_usb_bridge_serial_both.py's module docstring for why they are byte-identical.
                assert read_exactly(bench_serial, len(data_up), RX_TIMEOUT_S) == data_up
                assert read_exactly(plc_serial, len(data_up), RX_TIMEOUT_S) == data_up
            else:  # app: echoed straight back, no device involved
                assert read_exactly(plc_serial, len(data_up), RX_TIMEOUT_S) == data_up

            if bench_serial:
                if mode == "bridge":
                    data_down = b"dn"
                    bench_serial.write(data_down)
                    assert read_exactly(plc_serial, len(data_down), RX_TIMEOUT_S) == data_down
                else:  # both: single byte, deliberately -- see test_usb_bridge_serial_both.py's
                    # test_device_originated_pass_through_and_echo docstring for why a multi-byte
                    # device-originated write is not guaranteed to come back as two clean concatenated
                    # copies (uart_read()'s chunk-granular pass-through-then-echo).
                    data_down = b"d"
                    bench_serial.write(data_down)
                    got = read_exactly(plc_serial, len(data_down) * 2, RX_TIMEOUT_S)
                    assert got == data_down + data_down
        finally:
            plc_serial.close()
            if bench_serial:
                bench_serial.close()
    finally:
        _stop(plc, mode, io_config, request)


@pytest.mark.parametrize("channel", CHANNELS)
@pytest.mark.parametrize("mode", ["bridge", "both"])
def test_baud_switch_mid_session_through_bridge(
    plc, io_config, request: pytest.FixtureRequest, tb_client, mode: str, channel: str
) -> None:
    """The through-the-bridge version of test_serial_hal.py's test_baud_rate_switch_mid_session: start
    once at the first baud, then change the host's CDC line coding mid-session (pyserial `.baudrate =`)
    for every following rate in BAUD_RATES_TO_TEST, re-opening the bench adapter at the matching rate each
    time, and check a round trip still works. App mode is excluded on purpose: it never restarts the UART
    on a line-coding change (usb_bridge_serial.c's serial_on_events() only restarts it under
    usb_bridge_has_device()), so there is no physical-bus transition to exercise there."""
    _skip_if_channel_unsupported(channel)

    bench_port = hw.BENCH_PORT_BY_CHANNEL[channel](tb_client)
    if bench_port is None:
        pytest.skip(f"bench [iface.{channel}] adapter not present")

    first_baud = BAUD_RATES_TO_TEST[0]
    _start(plc, channel, mode, first_baud, io_config, request)
    try:
        plc_serial = serial.Serial(hw.PORT, first_baud, timeout=0.1, write_timeout=30)
        try:
            for baud in BAUD_RATES_TO_TEST:
                plc_serial.baudrate = baud
                time.sleep(0.2)  # let the CDC SET_LINE_CODING / UART restart settle
                with serial.Serial(bench_port, baud, timeout=0.1, write_timeout=30) as bench_serial:
                    bench_serial.reset_input_buffer()
                    plc_serial.reset_input_buffer()

                    data = f"b{baud}".encode()
                    plc_serial.write(data)
                    assert read_exactly(bench_serial, len(data), RX_TIMEOUT_S) == data, baud
                    if mode == "both":
                        # both also echoes USB-originated data back to the same USB connection (see
                        # test_usb_bridge_serial_both.py's test_usb_originated_pass_through_and_echo) --
                        # drain it now, or it sits in plc_serial's buffer and corrupts the next read below.
                        assert read_exactly(plc_serial, len(data), RX_TIMEOUT_S) == data, baud

                    # both: a single byte, deliberately -- see test_usb_bridge_serial_both.py's
                    # test_device_originated_pass_through_and_echo docstring for why a multi-byte
                    # device-originated write is not guaranteed to come back as two clean concatenated
                    # copies (uart_read()'s chunk-granular pass-through-then-echo).
                    data2 = f"d{baud}".encode() if mode == "bridge" else b"d"
                    bench_serial.write(data2)
                    expect = data2 if mode == "bridge" else data2 + data2
                    assert read_exactly(plc_serial, len(expect), RX_TIMEOUT_S) == expect, baud
        finally:
            plc_serial.close()
    finally:
        _stop(plc, mode, io_config, request)
