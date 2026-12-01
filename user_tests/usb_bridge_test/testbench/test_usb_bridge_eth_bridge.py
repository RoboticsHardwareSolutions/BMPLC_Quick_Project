"""HIL end-to-end test of usb_bridge, Eth target in Bridge mode -- the production `usb eth bridge` CLI
(usb_bridge_cli.c), NOT usb_bridge_echo. BMPLC_XL only (needs RHS_HAL_ETH; BMPLC_M is rejected by
usb_bridge_eth.c's eth_unsupported(), regression-tested in
test_usb_bridge_eth_app.py::test_bridge_both_not_available_on_m). Needs the HIL stand's [iface.eth]
bench port (testbench.toml) -- the only way to exercise the physical side of the bridge, same reasoning
as test_usb_bridge_can_bridge.py/test_usb_bridge_serial_bridge.py for CAN/serial.

Bridge mode is a pure pass-through in both directions (usb_bridge_i.h's has_app() is false for this
mode, so no app callback is ever registered -- compare against test_usb_bridge_eth_both.py's Both/
BridgeApp routing that layers an echo on top of this same pass-through). usb_bridge's counters for Eth
are frames, not bytes (usb_bridge.h's UsbBridgeState doc comment, same unit as CAN).
"""

from __future__ import annotations

import os
import re
from typing import Iterator

import pytest

import usb_bridge_hw as hw

scapy_all = pytest.importorskip("scapy.all")

# Bridge mode needs a physical Ethernet MAC (RHS_HAL_ETH) -- BMPLC_XL (STM32F765) only; see
# test_usb_bridge_eth_both.py's identical guard for the reasoning (same eth_unsupported() check).
_PLC_TYPE = os.environ.get("PLC_TYPE")
_MCU = os.environ.get("MCU", "")
_ETH_CAPABLE = (_PLC_TYPE == "BMPLC_XL") if _PLC_TYPE else _MCU.upper().startswith("STM32F765")

pytestmark = [
    hw.requires_hw,
    pytest.mark.profile_eth,
    pytest.mark.skipif(not _ETH_CAPABLE, reason="Eth Bridge needs RHS_HAL_ETH (BMPLC_XL / STM32F765)"),
]

ETHERTYPE = 0x88B7  # distinct from the App/Both test files' 0x88B5/0x88B6
RX_TIMEOUT_S = 2.0


@pytest.fixture
def bench_iface() -> str:
    iface = hw.eth_bench_iface()
    if iface is None:
        pytest.skip("bench [iface.eth] not present/configured (testbench.toml)")
    return iface


@pytest.fixture(scope="module", autouse=True)
def eth_bridge(plc) -> Iterator[str]:
    iface = hw.eth_bridge_start(plc, "bridge")
    try:
        yield iface
    finally:
        hw.eth_bridge_stop(plc)


def _by_ethertype(p) -> bool:
    return scapy_all.Ether in p and p[scapy_all.Ether].type == ETHERTYPE


def test_usb_originated_pass_through_only(eth_bridge: str, bench_iface: str) -> None:
    # dst is the bench NIC's own MAC, not hw.ETH_FIRMWARE_MAC -- see
    # test_usb_bridge_eth_both.py::test_usb_originated_pass_through_and_echo for why: a switch between the
    # board and the bench NIC would route a frame addressed to the board's own MAC straight back to the
    # board. Addressing the bench NIC forwards it to the bench port; a direct cable arrives either way.
    bench_mac = scapy_all.get_if_hwaddr(bench_iface)
    host_mac = scapy_all.get_if_hwaddr(eth_bridge)
    payload = bytes((i * 19 + 11) & 0xFF for i in range(64))
    sent = scapy_all.Ether(dst=bench_mac, src=host_mac, type=ETHERTYPE) / scapy_all.Raw(load=payload)

    # send from started_callback, not sendp() then sniff(): the ~ms USB->wire round trip can finish
    # before a separately-opened sniff() socket attaches, losing the frame (see test_usb_bridge_eth_app.py).
    captured = scapy_all.sniff(
        iface=bench_iface,
        timeout=RX_TIMEOUT_S,
        count=1,
        started_callback=lambda: scapy_all.sendp(sent, iface=eth_bridge, verbose=False),
        lfilter=_by_ethertype,
    )
    assert captured, "frame never reached the bench side"
    got = captured[0]
    assert got[scapy_all.Ether].dst == bench_mac
    assert got[scapy_all.Ether].src == host_mac
    assert bytes(got[scapy_all.Raw].load) == payload

    nothing_back = scapy_all.sniff(iface=eth_bridge, timeout=0.3, lfilter=_by_ethertype)
    assert not nothing_back, "Bridge mode has no app layer -- nothing should come back on the USB side"


def test_device_originated_pass_through_only(eth_bridge: str, bench_iface: str) -> None:
    bench_mac = scapy_all.get_if_hwaddr(bench_iface)
    payload = bytes((i * 23 + 13) & 0xFF for i in range(64))
    sent = scapy_all.Ether(dst=hw.ETH_FIRMWARE_MAC, src=bench_mac, type=ETHERTYPE) / scapy_all.Raw(load=payload)

    # send from started_callback -- same sniff-after-send race fix as the usb-originated test above
    captured = scapy_all.sniff(
        iface=eth_bridge,
        timeout=RX_TIMEOUT_S,
        count=1,
        started_callback=lambda: scapy_all.sendp(sent, iface=bench_iface, verbose=False),
        lfilter=_by_ethertype,
    )
    assert captured, "frame never reached the USB side"
    got = captured[0]
    assert got[scapy_all.Ether].dst == hw.ETH_FIRMWARE_MAC
    assert got[scapy_all.Ether].src == bench_mac
    assert bytes(got[scapy_all.Raw].load) == payload

    nothing_back = scapy_all.sniff(iface=bench_iface, timeout=0.3, lfilter=_by_ethertype)
    assert not nothing_back, "Bridge mode has no app layer -- nothing extra should reach the device side"


# usb_bridge_cli.c's usb_bridge_cli_state(): "device rx: %lu, rx drops: %lu, tx: %lu, tx errors: %lu,
# errors: %lu" -- positional, same reasoning as test_usb_bridge_eth_app.py's _STATE_RE ("tx:" alone is
# ambiguous with the usb rx/tx line above it in the same output).
_DEVICE_STATE_RE = re.compile(r"device rx: (\d+), rx drops: (\d+), tx: (\d+), tx errors: (\d+), errors: (\d+)")


def _device_state_counters(out: str) -> dict[str, int]:
    m = _DEVICE_STATE_RE.search(out)
    assert m, f"could not parse usb state from {out!r}"
    rx, rx_drops, tx, tx_errors, errors = (int(g) for g in m.groups())
    return {"rx": rx, "rx_drops": rx_drops, "tx": tx, "tx_errors": tx_errors, "errors": errors}


def test_state_counters_no_link_errors(eth_bridge: str, bench_iface: str, plc) -> None:
    """With the link up ([iface.eth]), a USB-originated frame must move device tx and add no tx error --
    tx errors come from eth_send()'s `else` branch (usb_bridge_eth.c), the PHY-down path, which this
    bench wiring closes once the link is up. We check the *delta*, not an absolute 0: the host's own
    USB-NCM background traffic (mDNS/IPv6) is forwarded and counted as tx errors during the seconds of
    link negotiation at start-up, before eth_poll() first sees MG_TCPIP_STATE_UP."""
    before = _device_state_counters(plc.run_until("usb state", "device rx:"))
    bench_mac = scapy_all.get_if_hwaddr(bench_iface)
    host_mac = scapy_all.get_if_hwaddr(eth_bridge)
    captured = scapy_all.sniff(
        iface=bench_iface,
        timeout=RX_TIMEOUT_S,
        count=1,
        started_callback=lambda: scapy_all.sendp(
            scapy_all.Ether(dst=bench_mac, src=host_mac, type=ETHERTYPE) / scapy_all.Raw(load=bytes(60)),
            iface=eth_bridge,
            verbose=False,
        ),
        lfilter=_by_ethertype,
    )
    assert captured, "frame never reached the bench side"
    after = _device_state_counters(plc.run_until("usb state", "device rx:"))

    assert after["tx"] > before["tx"]
    assert after["tx_errors"] == before["tx_errors"], "the link-up send must not add a tx error"
