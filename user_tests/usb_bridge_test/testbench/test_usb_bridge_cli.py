"""CLI `usb` (usb_bridge service) over RTT: explicit errors for targets / modes the board does not support, start / state / stop,
one bridge at a time. Needs RTT only (no USB port), see usb_bridge_hw.py."""

from __future__ import annotations

import pytest

import usb_bridge_hw as hw

pytestmark = [hw.requires_rtt, pytest.mark.profile_usb]

NO_ETH = "not supported on this board: no Ethernet"
NO_UART = "not supported on this board: no UART"
NO_RS422 = "not supported on this board: RS422 only exists on BMPLC_M"
F103_CAN = "not supported on this board: CAN and USB share SRAM on STM32F103"

# command -> expected reason, per board (J-Link MCU name)
UNSUPPORTED = {
    "STM32G0B1KC": {
        "eth": ("eth bridge", NO_ETH),
        "ethernet app": ("eth app", NO_ETH),
        "rs232": ("rs232 bridge", NO_UART),
        "rs485 both": ("rs485 both", NO_UART),
        "rs422": ("rs422 bridge", NO_UART),
    },
    "STM32F103RE": {
        "eth": ("eth bridge", NO_ETH),
        "can": ("can bridge", F103_CAN),
        "can both": ("can both", F103_CAN),
        # rs422 is intentionally absent here: RS422 only exists on BMPLC_M, so it's actually
        # supported on this board -- see usb_bridge_serial.c's serial_unsupported().
    },
    "STM32F765ZG": {
        # RS422 does not exist on BMPLC_XL at all (rhs_hal_serial.h's RHSHalSerialId doc
        # comment) -- usb_bridge_serial.c's serial_unsupported() rejects it before
        # rhs_hal_serial_init() would otherwise rhs_crash() the board.
        "rs422": ("rs422 bridge", NO_RS422),
    },
}


def _cases():
    mcu = hw.MCU or {"BMPLC_M": "STM32F103RE", "BMPLC_XL": "STM32F765ZG"}.get(hw.PLC_TYPE or "", "")
    return sorted(UNSUPPORTED.get(mcu, {}).items())


@pytest.mark.parametrize(("args", "expected"), _cases() or [pytest.param(None, None, marks=pytest.mark.skip("all supported"))])
def test_unsupported_is_reported(plc, args: str, expected: tuple[str, str]) -> None:
    what, reason = expected
    out = plc.run_until(f"usb {args}", "error")
    assert f"error: {what}: {reason}" in out, out
    assert "stopped" in plc.run_until("usb state", "stopped")


def test_unknown_target_and_mode(plc) -> None:
    out = plc.run_until("usb foo", "error")
    assert "error: unknown target 'foo'" in out, out
    out = plc.run_until("usb can bogus", "error")
    assert "error: unknown mode 'bogus'" in out, out
    assert "stopped" in plc.run_until("usb state", "stopped")


def test_start_state_stop_and_one_at_a_time(plc) -> None:
    out = plc.run_until("usb rs232 app 19200", "started")
    assert "started rs232 app" in out, out
    try:
        state = plc.run_until("usb state", "app rx")
        assert "rs232 app" in state and "baudrate: 19200" in state, state
        out = plc.run_until("usb_bridge_echo can", "error")
        assert "another bridge is running" in out, out
        out = plc.run_until("usb can app", "error")
        assert "error: running, usb stop first" in out, out
    finally:
        assert "stopped" in plc.run_until("usb stop", "stopped")
    assert "stopped" in plc.run_until("usb state", "stopped")
