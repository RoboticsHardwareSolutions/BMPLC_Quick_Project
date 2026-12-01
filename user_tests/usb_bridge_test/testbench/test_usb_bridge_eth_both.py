"""HIL end-to-end test of usb_bridge, Eth target in Both/BridgeApp mode (`usb_bridge_echo eth both`).
BMPLC_XL only -- Both mode needs a physical Ethernet MAC (RHS_HAL_ETH), which BMPLC_M doesn't have; see
usb_bridge_eth.c's mode-aware eth_unsupported(), regression-tested on BMPLC_M in
test_usb_bridge_eth_app.py::test_bridge_both_not_available_on_m.

Needs the HIL stand's [iface.eth] bench port (testbench.toml) -- an Ethernet link to BMPLC_XL's RJ45
(direct cable or through a switch; the USB-originated tests address the bench NIC's own MAC so a switch
forwards to it, see test_usb_originated_pass_through_and_echo), standing in for "the device side" the
same way [iface.canbus]/[iface.rs232] etc. do for CAN/serial Both-mode tests.

Routing, read directly off usb_bridge_eth.c: in Both mode, eth_usb_recv_cb() always forwards USB-origin
frames to the device MAC (when usb_bridge_has_device()) AND delivers them to the app callback;
eth_poll() always forwards device-origin frames to USB AND delivers them to the app callback.
echo_on_eth() always replies to UsbBridgePortUsb only -- same "echo always targets USB" rule as CAN/
serial Both (test_usb_bridge_can_both.py/test_usb_bridge_serial_both.py). Unlike serial's byte-identical
echo (which could only be told apart from the pass-through copy by count/order), echo_on_eth() swaps
the frame's destination/source MAC, so here the two copies are directly distinguishable by content:

  - A frame sent on the USB side (NCM iface) is forwarded unmodified to the bench [iface.eth] NIC
    (pass-through, exactly once, same MACs as sent) AND separately echoed back on the USB side with its
    MACs swapped.
  - A frame sent on the bench [iface.eth] NIC is forwarded unmodified to the USB side (pass-through,
    same MACs as sent) AND separately echoed back on the USB side with its MACs swapped -- so the USB
    side sees it twice (one unmodified, one swapped); the bench side sees nothing extra.
"""

from __future__ import annotations

import os
import re
import time
from typing import Iterator

import pytest

import usb_bridge_hw as hw

scapy_all = pytest.importorskip("scapy.all")

# Both/BridgeApp needs a physical Ethernet MAC (RHS_HAL_ETH) -- BMPLC_XL (STM32F765) only;
# usb_bridge_eth.c's eth_unsupported() rejects everything else, regression-tested on BMPLC_M in
# test_usb_bridge_eth_app.py::test_bridge_both_not_available_on_m. On the stand PLC_TYPE says so
# directly; on the desk (no PLC_TYPE) there's only MCU to go by.
_PLC_TYPE = os.environ.get("PLC_TYPE")
_MCU = os.environ.get("MCU", "")
_ETH_CAPABLE = (_PLC_TYPE == "BMPLC_XL") if _PLC_TYPE else _MCU.upper().startswith("STM32F765")

pytestmark = [
    hw.requires_hw,
    pytest.mark.profile_eth,
    pytest.mark.skipif(not _ETH_CAPABLE, reason="Eth Both/BridgeApp needs RHS_HAL_ETH (BMPLC_XL / STM32F765)"),
]

# Distinct from test_usb_bridge_eth_app.py's 0x88B5 -- keeps the two files' traffic from ever matching
# the same sniff() filter if they somehow ran against the same bench at once.
ETHERTYPE = 0x88B6
RX_TIMEOUT_S = 2.0

# Not get_if_hwaddr(eth_both): same finding as test_usb_bridge_eth_app.py's TEST_SRC_MAC -- macOS
# mirrors the firmware's USB-descriptor MAC onto the USB-NCM interface's own hardware address, so
# get_if_hwaddr(eth_both) == hw.ETH_FIRMWARE_MAC. echo_on_eth() swaps src/dst, but swapping two
# identical MAC values is a no-op on the wire -- using the real interface MAC as our source would make
# this test unable to tell "the firmware actually swapped the MACs" apart from "it echoed the frame
# completely unchanged", for the exact same reason the app-mode test couldn't.
# Distinct from test_usb_bridge_eth_app.py's "..._01" -- not load-bearing, just keeps the two files'
# traffic visibly distinct in a capture.
TEST_SRC_MAC = "02:00:00:00:00:02"


@pytest.fixture
def bench_iface() -> str:
    iface = hw.eth_bench_iface()
    if iface is None:
        pytest.skip("bench [iface.eth] not present/configured (testbench.toml)")
    return iface


@pytest.fixture(scope="module", autouse=True)
def eth_both(plc) -> Iterator[str]:
    iface = hw.eth_echo_start(plc, "both")
    try:
        yield iface
    finally:
        hw.eth_echo_stop(plc)


def _by_ethertype(p) -> bool:
    return scapy_all.Ether in p and p[scapy_all.Ether].type == ETHERTYPE


def test_usb_originated_pass_through_and_echo(eth_both: str, bench_iface: str) -> None:
    # dst is the bench NIC's own MAC, not hw.ETH_FIRMWARE_MAC: the pass-through copy is transmitted onto
    # the bench link, and if the stand puts a switch between the board and the bench NIC, the switch has
    # learned ETH_FIRMWARE_MAC on the board's own port (the board constantly sources USB-NCM traffic from
    # it), so a frame addressed there is sent straight back to the board, never reaching the bench NIC.
    # Addressing the bench NIC makes the switch forward it to the bench port; on a direct cable it arrives
    # either way. The echo (echo_on_eth() swaps src/dst) therefore comes back src=bench_mac, dst=TEST_SRC_MAC.
    bench_mac = scapy_all.get_if_hwaddr(bench_iface)
    payload = bytes((i * 13 + 3) & 0xFF for i in range(64))
    sent = scapy_all.Ether(dst=bench_mac, src=TEST_SRC_MAC, type=ETHERTYPE) / scapy_all.Raw(load=payload)

    # One send produces two copies on two different interfaces (pass-through on the bench, echo on the
    # USB side), so both sniffers must already be listening before the send -- a sniff() opened *after*
    # sendp() races the ~ms round trip and loses the frame (same reason test_usb_bridge_eth_app.py sends
    # from a started_callback). AsyncSniffer lets us arm both, then send once.
    bench_sniffer = scapy_all.AsyncSniffer(iface=bench_iface, lfilter=_by_ethertype)
    echo_sniffer = scapy_all.AsyncSniffer(
        iface=eth_both, lfilter=lambda p: _by_ethertype(p) and p[scapy_all.Ether].src == bench_mac
    )
    bench_sniffer.start()
    echo_sniffer.start()
    time.sleep(0.3)  # let both BPF sockets attach before sending
    scapy_all.sendp(sent, iface=eth_both, verbose=False)
    time.sleep(RX_TIMEOUT_S)
    pass_through = bench_sniffer.stop()
    echo = echo_sniffer.stop()

    assert pass_through, "pass-through copy never reached the bench side"
    # exactly one: the echo targets UsbBridgePortUsb only, so it must never also reach the bench side
    assert len(pass_through) == 1, [p.summary() for p in pass_through]
    pt = pass_through[0]
    assert pt[scapy_all.Ether].dst == bench_mac
    assert pt[scapy_all.Ether].src == TEST_SRC_MAC
    assert bytes(pt[scapy_all.Raw].load) == payload

    assert echo, "echo copy never came back on the USB side"
    assert echo[0][scapy_all.Ether].dst == TEST_SRC_MAC
    assert bytes(echo[0][scapy_all.Raw].load) == payload


def test_device_originated_pass_through_and_echo(eth_both: str, bench_iface: str) -> None:
    bench_mac = scapy_all.get_if_hwaddr(bench_iface)
    payload = bytes((i * 17 + 5) & 0xFF for i in range(64))
    sent = scapy_all.Ether(dst=hw.ETH_FIRMWARE_MAC, src=bench_mac, type=ETHERTYPE) / scapy_all.Raw(load=payload)

    # send from started_callback: a sniff() opened after sendp() races the ~ms round trip and can lose
    # both copies (same fix as test_usb_originated_pass_through_and_echo / test_usb_bridge_eth_app.py)
    captured = scapy_all.sniff(
        iface=eth_both,
        timeout=RX_TIMEOUT_S,
        count=2,
        started_callback=lambda: scapy_all.sendp(sent, iface=bench_iface, verbose=False),
        lfilter=_by_ethertype,
    )
    assert len(captured) == 2, f"expected pass-through + echo on the USB side, got {[p.summary() for p in captured]}"

    by_src = {p[scapy_all.Ether].src: p for p in captured}
    assert set(by_src) == {bench_mac, hw.ETH_FIRMWARE_MAC}, [p.summary() for p in captured]

    pass_through = by_src[bench_mac]
    assert pass_through[scapy_all.Ether].dst == hw.ETH_FIRMWARE_MAC
    assert bytes(pass_through[scapy_all.Raw].load) == payload

    echo = by_src[hw.ETH_FIRMWARE_MAC]
    assert echo[scapy_all.Ether].dst == bench_mac
    assert bytes(echo[scapy_all.Raw].load) == payload

    extra = scapy_all.sniff(iface=bench_iface, timeout=0.3, lfilter=_by_ethertype)
    assert not extra, "nothing extra should reach the device side"


# usb_bridge_echo.c's echo_state() line -- same positional parse as test_usb_bridge_eth_app.py's
# _STATE_RE ("tx:" alone is ambiguous between usb_tx and app_tx on that line).
_STATE_RE = re.compile(r"usb rx: (\d+), tx: (\d+), tx drops: (\d+), app rx: (\d+), tx: (\d+)")
# echo_state()'s Eth-only extra line (device-side counters + live link)
_DEVICE_RE = re.compile(r"device rx: (\d+), tx: (\d+), tx errors: (\d+), link: (\d+)")


def _counters(plc) -> dict[str, int]:
    out = plc.run_until("usb_bridge_echo state", "link:")
    m = _STATE_RE.search(out)
    d = _DEVICE_RE.search(out)
    assert m and d, f"could not parse echo state from {out!r}"
    usb_rx, usb_tx, usb_tx_drops, app_rx, app_tx = (int(g) for g in m.groups())
    dev_rx, dev_tx, dev_tx_errors, link = (int(g) for g in d.groups())
    return {
        "usb_rx": usb_rx,
        "usb_tx": usb_tx,
        "app_rx": app_rx,
        "app_tx": app_tx,
        "dev_rx": dev_rx,
        "dev_tx": dev_tx,
        "dev_tx_errors": dev_tx_errors,
        "link": link,
    }


def _wait_growth(plc, baseline: dict[str, int], keys: list[str], timeout: float = 4.0) -> dict[str, int]:
    """Poll echo-state until every counter in `keys` exceeds its baseline (or timeout) -- a single
    post-sleep sample races the RTT roundtrip against the frame's own propagation."""
    deadline = time.monotonic() + timeout
    cur = _counters(plc)
    while time.monotonic() < deadline and not all(cur[k] > baseline[k] for k in keys):
        time.sleep(0.2)
        cur = _counters(plc)
    return cur


def test_both_counters_see_both_directions(eth_both: str, bench_iface: str, plc) -> None:
    """BridgeApp's defining semantics, asserted on the counters directly rather than inferred from the
    echo: the app layer (app_rx) sees frames from BOTH sides, while the device-side counters move only
    for their own direction (dev_tx only for USB-origin forwards, dev_rx only for wire-origin)."""
    bench_mac = scapy_all.get_if_hwaddr(bench_iface)
    before = _counters(plc)
    assert before["link"] == 1, before

    usb_frame = scapy_all.Ether(dst=bench_mac, src=TEST_SRC_MAC, type=ETHERTYPE) / scapy_all.Raw(load=bytes(50))
    scapy_all.sendp(usb_frame, iface=eth_both, verbose=False)
    mid = _wait_growth(plc, before, ["usb_rx", "dev_tx", "app_rx"])
    assert mid["usb_rx"] > before["usb_rx"]
    assert mid["dev_tx"] > before["dev_tx"], "USB-origin frame must be forwarded to the MAC"
    assert mid["app_rx"] > before["app_rx"], "the app must see USB-origin frames too"

    wire_frame = scapy_all.Ether(dst=hw.ETH_FIRMWARE_MAC, src=bench_mac, type=ETHERTYPE) / scapy_all.Raw(load=bytes(50))
    scapy_all.sendp(wire_frame, iface=bench_iface, verbose=False)
    after = _wait_growth(plc, mid, ["dev_rx", "usb_tx", "app_rx"])
    assert after["dev_rx"] > mid["dev_rx"], "wire-origin frame must be received from the MAC"
    assert after["usb_tx"] > mid["usb_tx"], "wire-origin frame must be forwarded to the host"
    assert after["app_rx"] > mid["app_rx"], "the app must see wire-origin frames too"
    assert after["dev_tx_errors"] == before["dev_tx_errors"], "no device tx errors with the link up"


def test_app_send_to_device_reaches_wire(eth_both: str, bench_iface: str, plc) -> None:
    """The one app-initiated path onto the physical wire: usb_bridge_data_send(UsbBridgePortDevice)
    (eth_app_send() -> eth_send(), usb_bridge_eth.c), driven via `burst <n> device`. Nothing else in
    the eth suite sends app->device -- the App-mode twin of this contract (it must FAIL there) is
    test_usb_bridge_eth_app.py::test_app_mode_rejects_device_send."""
    count = 20
    sniffer = scapy_all.AsyncSniffer(
        iface=bench_iface,
        lfilter=lambda p: scapy_all.Ether in p and p[scapy_all.Ether].type == 0x88B7,  # ECHO_ETH_BURST_ETHERTYPE
    )
    sniffer.start()
    time.sleep(0.3)
    out = plc.run_until(f"usb_bridge_echo burst {count} device", f"sent {count}", timeout=10.0)
    assert f"sent {count}" in out, out
    assert "burst send failed" not in out, out
    time.sleep(0.5)
    captured = sniffer.stop()

    seqs = sorted((p[scapy_all.Raw].load[0] << 8) | p[scapy_all.Raw].load[1] for p in captured)
    assert len(seqs) >= count * 0.9, f"only {len(seqs)}/{count} app->device frames reached the wire: {seqs}"
    assert len(seqs) == len(set(seqs)), f"duplicate sequence numbers on the wire: {seqs}"


def test_usb_origin_small_burst_routing(eth_both: str, bench_iface: str, plc) -> None:
    """Both-mode routing under a small burst instead of a single frame -- every USB-origin frame does
    double duty (forward to the wire + app delivery + echo), the heaviest per-frame path in the suite.
    50 sequence-numbered frames must each arrive exactly once on the bench (no loss, no duplication)
    and produce exactly one echo back on the USB side."""
    bench_mac = scapy_all.get_if_hwaddr(bench_iface)
    count = 50

    bench_sniffer = scapy_all.AsyncSniffer(iface=bench_iface, lfilter=_by_ethertype)
    echo_sniffer = scapy_all.AsyncSniffer(
        iface=eth_both, lfilter=lambda p: _by_ethertype(p) and p[scapy_all.Ether].src == bench_mac
    )
    bench_sniffer.start()
    echo_sniffer.start()
    time.sleep(0.3)
    frames = []
    for i in range(count):
        payload = bytes([i >> 8, i & 0xFF]) + bytes(48)
        frames.append(scapy_all.Ether(dst=bench_mac, src=TEST_SRC_MAC, type=ETHERTYPE) / scapy_all.Raw(load=payload))
    scapy_all.sendp(frames, iface=eth_both, verbose=False)
    time.sleep(RX_TIMEOUT_S)
    passed = bench_sniffer.stop()
    echoed = echo_sniffer.stop()

    pass_seqs = sorted((p[scapy_all.Raw].load[0] << 8) | p[scapy_all.Raw].load[1] for p in passed)
    echo_seqs = sorted((p[scapy_all.Raw].load[0] << 8) | p[scapy_all.Raw].load[1] for p in echoed)
    assert len(pass_seqs) == len(set(pass_seqs)), f"duplicated pass-through frames: {pass_seqs}"
    assert len(echo_seqs) == len(set(echo_seqs)), f"duplicated echoes: {echo_seqs}"
    assert len(pass_seqs) >= count * 0.9, f"pass-through lost too much: {len(pass_seqs)}/{count}"
    assert len(echo_seqs) >= count * 0.9, f"echo lost too much: {len(echo_seqs)}/{count}"


def test_stop_and_switch_target_from_both(plc, io_config, request: pytest.FixtureRequest) -> None:
    """Must run last (the switch re-enumerates USB under a possibly different en* name, going stale for
    later tests -- same reasoning as test_usb_bridge_eth_app.py's test of the same name, which only
    covers App mode). Both is the variant whose stop path tears down a LIVE Ethernet MAC: eth_stop()
    (usb_bridge_eth.c) must silence ETH_IRQn before freeing mongoose's receive queue, or background
    bench traffic lands in freed heap and the NEXT target start crashes -- exactly the delayed
    HardFault this switch reproduced on real hardware (2026-12-01) before the ordering fix."""
    serial = pytest.importorskip("serial")

    hw.eth_echo_stop(plc)
    hw.echo_start(plc, "rs232", io_config, request)

    with serial.Serial(hw.PORT, 9600, timeout=0.5) as ser:
        ser.write(b"both!")
        assert ser.read(5) == b"both!"

    hw.echo_stop(plc, io_config, request)
    hw.eth_echo_start(plc, "both")  # back for the module fixture teardown
