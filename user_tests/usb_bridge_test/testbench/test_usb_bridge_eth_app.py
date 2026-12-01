"""Host test of usb_bridge, Eth target in App mode (../target/usb_bridge_echo.c, `usb_bridge_echo eth`).

Runs on BOTH BMPLC_M and BMPLC_XL: App mode never touches a physical Ethernet MAC (usb_bridge_i.h's
usb_bridge_has_device() is false for it), so it needs nothing beyond USB NCM -- see usb_bridge_eth.c's
top comment. No HIL stand bench adapter needed (unlike test_usb_bridge_eth_both.py/_bridge.py, which
need [iface.eth] for the physical side); just the board over USB (as a USB-NCM network interface, found
by MAC -- see usb_bridge_hw.py's eth_find_iface()) plus the J-Link for RTT.

Echo rule (usb_bridge_echo.c's echo_on_eth): the frame's destination/source MAC (its first 12 bytes)
come back swapped, EtherType and payload unchanged -- a content-visible marker, unlike RS232/RS485's
byte-identical echo. Payloads below 46 bytes deliberately not exercised here: a standalone Ethernet
frame under the 60-byte wire minimum gets padded by the host NIC on send, which would make an exact
echo-payload comparison ambiguous about where the real payload ends.

    USB_BRIDGE_PORT=... JLINK_SERIAL=... MCU=... uv run pytest user_tests/usb_bridge_test/testbench/test_usb_bridge_eth_app.py -v
"""

from __future__ import annotations

import os
import re
import threading
import time
from typing import Iterator

import pytest

import usb_bridge_hw as hw

scapy_all = pytest.importorskip("scapy.all")

pytestmark = [hw.requires_hw, pytest.mark.profile_eth]

ETHERTYPE = 0x88B5  # IEEE 802 "Local Experimental Ethertype 1" -- neutral, no ARP/IP stack interference
RX_TIMEOUT_S = 2.0

# usb_bridge_echo.c's echo_eth_burst(): EtherType for app-initiated (CLI-thread/queue-path) frames,
# distinct from this file's own ETHERTYPE (0x88B5) and test_usb_bridge_eth_both.py's 0x88B6, so a
# capture can tell "a frame we sent to be echoed" apart from "a frame the firmware sent on its own".
BURST_ETHERTYPE = 0x88B7

# Not get_if_hwaddr(iface): macOS mirrors the firmware's USB-descriptor MAC onto this interface's own
# hardware address (same effect usb_bridge_hw.py's eth_net_start() documents for "eth ip"), so
# get_if_hwaddr(iface) == hw.ETH_FIRMWARE_MAC. Using that as our source MAC would make a sent frame and
# the firmware's swapped-MAC reply byte-identical -- any echo of our own outbound frame would pass every
# check below without the firmware having done anything. A made-up MAC keeps the swap observable.
TEST_SRC_MAC = "02:00:00:00:00:01"


@pytest.fixture(scope="module", autouse=True)
def eth_echo(plc) -> Iterator[str]:
    iface = hw.eth_echo_start(plc, "app")
    try:
        yield iface
    finally:
        hw.eth_echo_stop(plc)


def _echo(iface: str, payload: bytes, timeout: float = RX_TIMEOUT_S) -> bytes:
    sent = scapy_all.Ether(dst=hw.ETH_FIRMWARE_MAC, src=TEST_SRC_MAC, type=ETHERTYPE) / scapy_all.Raw(load=payload)

    # started_callback, not sendp() then a separate sniff(): for a 46-byte payload (60 bytes on the
    # wire, the Ethernet minimum) the round trip can finish before a newly-opened sniff() socket
    # attaches, losing the reply -- a delay *after* sendp() doesn't help, since the loss happens before
    # sniff() ever opens. 500/1500-byte payloads only "worked" before by accident (USB NCM segments them
    # into more packets, buying just enough time). started_callback guarantees the listener is live
    # before we send.
    captured = scapy_all.sniff(
        iface=iface,
        timeout=timeout,
        count=1,
        started_callback=lambda: scapy_all.sendp(sent, iface=iface, verbose=False),
        lfilter=lambda p: scapy_all.Ether in p
        and p[scapy_all.Ether].src == hw.ETH_FIRMWARE_MAC
        and p[scapy_all.Ether].type == ETHERTYPE,
    )
    assert captured, f"no echo for a {len(payload)}-byte payload"
    reply = captured[0]
    assert reply[scapy_all.Ether].dst == TEST_SRC_MAC, "echo must swap the destination MAC back to the host"
    assert reply[scapy_all.Ether].src == hw.ETH_FIRMWARE_MAC, "echo must swap the source MAC to the firmware's"
    return bytes(reply[scapy_all.Raw].load)


@pytest.mark.parametrize("size", [46, 500, 1500])
def test_echo_round_trip(eth_echo: str, size: int) -> None:
    payload = bytes((i * 31 + 7) & 0xFF for i in range(size))
    assert _echo(eth_echo, payload) == payload


# usb_bridge_echo.c's echo_state(): "open: %d, baudrate: %lu, usb rx: %lu, tx: %lu, tx drops: %lu,
# app rx: %lu, tx: %lu" -- "tx:" alone is ambiguous (it's both usb_tx and app_tx), so this must match
# the whole line positionally rather than look up any single field name as a substring.
_STATE_RE = re.compile(
    r"usb rx: (\d+), tx: (\d+), tx drops: (\d+), app rx: (\d+), tx: (\d+)"
)


def _state_counters(out: str) -> dict[str, int]:
    m = _STATE_RE.search(out)
    assert m, f"could not parse echo state from {out!r}"
    usb_rx, usb_tx, usb_tx_drops, app_rx, app_tx = (int(g) for g in m.groups())
    return {"usb_rx": usb_rx, "usb_tx": usb_tx, "usb_tx_drops": usb_tx_drops, "app_rx": app_rx, "app_tx": app_tx}


def test_state_counters_move(eth_echo: str, plc) -> None:
    before = _state_counters(plc.run_until("usb_bridge_echo state", "open:"))
    _echo(eth_echo, bytes(60))
    after = _state_counters(plc.run_until("usb_bridge_echo state", "open:"))

    assert after["usb_rx"] > before["usb_rx"]
    assert after["app_rx"] > before["app_rx"]
    assert after["app_tx"] > before["app_tx"]


def test_second_bridge_refused(eth_echo: str, plc) -> None:
    """usb_bridge.c's usb_bridge_running: one bridge at a time, enforced for the **production** `usb`
    CLI too, not just usb_bridge_echo's test CLI -- both call usb_bridge_start() on the same singleton.
    "usb eth app" specifically: Eth App has no board-specific unsupported() restriction on either board
    (unlike e.g. CAN Bridge on BMPLC_M), so a second-start attempt can only fail for the reason actually
    under test -- "another bridge is running" -- not some unrelated capability reason."""
    out = plc.run_until("usb eth app", "error", timeout=5.0)
    assert "error" in out, out
    assert "another bridge is running" in out, out
    assert "stopped" in plc.run_until("usb state", "stopped"), "the refused attempt must not have left a cli_bridge"

    # Our own bridge (the eth_echo fixture) must still be unaffected by the refused attempt.
    assert _echo(eth_echo, bytes(60)) == bytes(60)


def test_app_burst_queue_path(eth_echo: str, plc) -> None:
    """`usb_bridge_echo burst <n>` for the Eth target (echo_eth_burst()): sends n frames from the CLI
    thread, not the bridge thread -- usb_bridge_data_send()'s *queued* path, unlike echo_on_eth()'s
    replies (bridge thread, direct path, triggered by an inbound USB frame). Nothing else in this file
    exercises the queued path for Eth."""
    started = threading.Event()
    sniffer = scapy_all.AsyncSniffer(
        iface=eth_echo,
        lfilter=lambda p: scapy_all.Ether in p and p[scapy_all.Ether].type == BURST_ETHERTYPE,
        started_callback=started.set,
    )
    sniffer.start()
    assert started.wait(timeout=5.0), "capture never started"

    count = 200
    before = _state_counters(plc.run_until("usb_bridge_echo state", "open:"))
    out = plc.run_until(f"usb_bridge_echo burst {count}", f"sent {count}", timeout=10.0)
    time.sleep(0.3)  # let the last few frames actually arrive before stopping the capture
    captured = sniffer.stop()
    after = _state_counters(plc.run_until("usb_bridge_echo state", "open:"))

    assert f"sent {count}" in out, out
    # >=, not ==: this interface also carries the host OS's own background broadcast traffic (mDNS,
    # ARP, ...) -- echo_on_eth() (the data callback registered for this target) echoes *any* inbound
    # USB frame regardless of EtherType, so that traffic bumps app_tx too, independently of our burst.
    assert after["app_tx"] - before["app_tx"] >= count, "queue-path sends must all reach app_send()"

    seqs = sorted((p[scapy_all.Raw].load[0] << 8) | p[scapy_all.Raw].load[1] for p in captured)
    assert len(seqs) >= count * 0.9, f"only captured {len(seqs)}/{count} burst frames: {seqs}"
    assert len(seqs) == len(set(seqs)), f"duplicate sequence numbers: {seqs}"


def test_app_mode_rejects_device_send(eth_echo: str, plc) -> None:
    """usb_bridge.h's contract: "Sending to UsbBridgePortDevice in UsbBridgeModeApp fails" --
    usb_bridge_app_send()'s has_device() guard (usb_bridge.c). `burst <n> device` aims
    usb_bridge_data_send() at the device port; in App mode every attempt returns false immediately,
    which echo_eth_burst() reports after its bounded retry instead of silently counting the frame."""
    out = plc.run_until("usb_bridge_echo burst 1 device", "burst send failed", timeout=10.0)
    assert "burst send failed at 0" in out, out
    assert "sent 1" not in out, out  # the CLI must not report success after a reported failure

    # the bridge must be fully unaffected: a normal echo still round-trips
    assert _echo(eth_echo, bytes(60)) == bytes(60)


def test_bridge_both_not_available_on_m(plc) -> None:
    """Regression for usb_bridge_eth.c's mode-aware eth_unsupported(): BMPLC_M has no Ethernet MAC, so
    Bridge/BridgeApp must be rejected even while this module's own App-mode bridge is already running
    (unsupported() runs before usb_bridge_check()'s "another bridge is running" check).

    Must run after every other eth_echo-dependent test: echo_start() always calls echo_stop() first,
    unconditionally, before usb_bridge_check() -- so "usb_bridge_echo eth both" tears down the
    fixture's running bridge even though the attempt itself then gets rejected. Any test after this
    one that expects eth_echo's bridge (or its cached `iface` name) to still be alive would see a dead
    bridge instead."""
    if os.environ.get("PLC_TYPE") != "BMPLC_M":
        pytest.skip("checks BMPLC_M's specific lack of an Ethernet MAC")
    out = plc.run_until("usb_bridge_echo eth both", "error:", timeout=5.0)
    assert "started" not in out, out
    assert "no Ethernet MAC" in out, out


def test_stop_and_switch_target(plc, io_config, request: pytest.FixtureRequest) -> None:
    """Must run last: switching away from Eth re-enumerates the USB-NCM interface under a possibly
    *different* en* name (macOS's own index, not under firmware control), so the module-scoped
    eth_echo fixture's cached `iface` would go stale for any later test.

    Mirrors test_usb_bridge_serial_app.py's test of the same name: usb_bridge is one singleton shared
    by every target, so stopping Eth and starting RS232 is the same stop-then-switch path a real
    application would hit. Also exercises UsbBridgeOpenCallback (usb_bridge.h) via RS232's DTR, not
    Eth's own stop: usb_bridge_stop() breaks the worker loop on UsbBridgeEvtStop before it ever reaches
    the open-edge check, so an explicit stop while open never fires a closing edge -- DTR toggling
    while the bridge stays alive is the one transition this echo app can demonstrate."""
    serial = pytest.importorskip("serial")

    hw.eth_echo_stop(plc)
    hw.echo_start(plc, "rs232", io_config, request)

    with serial.Serial(hw.PORT, 9600, timeout=0.5) as ser:
        ser.write(b"rs232")
        assert ser.read(5) == b"rs232"
        state = plc.run_until("usb_bridge_echo state", "open:")
        assert re.search(r"open: 1\b", state), state  # pyserial raises DTR
        assert "open changed: 1" in state, f"open_callback did not fire on DTR assert: {state!r}"

    # Port now closed: DTR drops. No command needed to observe it -- echo_on_open() prints on its own,
    # from the bridge thread, as soon as the worker notices the edge; just give it a moment and drain
    # whatever is sitting in the RTT buffer.
    time.sleep(0.2)
    drained = plc.run("", timeout=0.5)
    assert "open changed: 0" in drained, f"open_callback did not fire on DTR drop: {drained!r}"

    hw.echo_stop(plc, io_config, request)
    hw.eth_echo_start(plc, "app")  # back for the module fixture teardown
