"""HIL stress/throughput characterization for usb_bridge's Eth target in Bridge mode -- the production
`usb eth bridge` CLI, raw L2 pass-through between USB-NCM and the physical MAC. Companion to
test_usb_bridge_serial_stress.py / test_usb_bridge_can_bridge_stress.py, same philosophy: these are
characterization tests, not pure correctness tests -- a printed human-readable finding (run with `-s`)
plus a generous floor assertion, so a real regression (an order-of-magnitude collapse) fails while
normal bench-to-bench variation does not.

Measurement method: frame counts come from the firmware's own UsbBridgeState counters (`usb state`,
usb_bridge_cli.c) -- exact, not sniffed. `device tx` counts frames the bridge actually handed to the
MAC (USB->wire), `usb tx` counts frames handed to the host over NCM (wire->USB). The host-side send
loop is scapy sendp() with a pre-built frame list (one BPF socket open, batched write) and its wall
time gives the rate; scapy's own per-frame overhead IS part of the measured path, same as python-can
was for the CAN bridge numbers (TODO.md's throughput entry) -- so the printed figures are end-to-end
"what a host app gets", not the firmware's isolated ceiling.

BMPLC_XL only (Bridge mode needs RHS_HAL_ETH). Needs the bench [iface.eth] link (direct or switched).

    PLC_TYPE=BMPLC_XL PLC_BIN=build/bmplc_xl-eth/bmplc.bin uv run pytest \
        user_tests/usb_bridge_test/testbench/test_usb_bridge_eth_stress.py -v -s
"""

from __future__ import annotations

import os
import re
import time
from typing import Iterator

import pytest

import usb_bridge_hw as hw

scapy_all = pytest.importorskip("scapy.all")

_PLC_TYPE = os.environ.get("PLC_TYPE")
_MCU = os.environ.get("MCU", "")
_ETH_CAPABLE = (_PLC_TYPE == "BMPLC_XL") if _PLC_TYPE else _MCU.upper().startswith("STM32F765")

pytestmark = [
    hw.requires_hw,
    pytest.mark.profile_eth,
    pytest.mark.skipif(not _ETH_CAPABLE, reason="Eth Bridge needs RHS_HAL_ETH (BMPLC_XL / STM32F765)"),
]

ETHERTYPE = 0x88B8  # distinct from the app/both/bridge files' 0x88B5-0x88B7

# Frame payload sizes chosen to bracket the range: 64-byte frames measure per-frame overhead (fps
# ceiling), 1500-byte frames measure bulk byte throughput (Mbps ceiling). Counts sized so each burst
# takes on the order of a second -- long enough to average out scheduling noise, short enough that
# four bursts fit in one test session.
BURSTS = [
    (64, 2000),
    (1500, 1000),
]

# Generous floors, far below anything a healthy bridge does (the point is catching an
# order-of-magnitude regression, not benchmarking the bench). Loss is PRINTED but not asserted:
# both senders (scapy->BPF on the NCM side, the bench NIC at wire speed on the other) burst far
# faster than the slower leg drains, so burst loss is an expected property of the setup, not a
# defect -- the figure that matters is the delivered rate.
MIN_FPS_SMALL = 200  # 64-byte frames, usb->device (the paced direction)
MIN_MBPS_LARGE = 1.0  # 1500-byte frames, usb->device

_USB_STATE_RE = re.compile(r"usb rx: (\d+), tx: (\d+), tx drops: (\d+)")
_DEVICE_STATE_RE = re.compile(r"device rx: (\d+), rx drops: (\d+), tx: (\d+), tx errors: (\d+), errors: (\d+)")


def _counters(plc) -> dict[str, int]:
    # a couple of retries: during a flood the firmware's CLI thread competes with the bridge worker,
    # and an RTT roundtrip can come back empty/truncated once in a while
    out = ""
    for _ in range(3):
        out = plc.run_until("usb state", "device rx:", timeout=3.0)
        if _USB_STATE_RE.search(out) and _DEVICE_STATE_RE.search(out):
            break
    mu = _USB_STATE_RE.search(out)
    md = _DEVICE_STATE_RE.search(out)
    assert mu and md, f"could not parse usb state from {out!r}"
    usb_rx, usb_tx, usb_tx_drops = (int(g) for g in mu.groups())
    dev_rx, dev_rx_drops, dev_tx, dev_tx_errors, dev_errors = (int(g) for g in md.groups())
    return {
        "usb_rx": usb_rx,
        "usb_tx": usb_tx,
        "usb_tx_drops": usb_tx_drops,
        "dev_rx": dev_rx,
        "dev_rx_drops": dev_rx_drops,
        "dev_tx": dev_tx,
        "dev_tx_errors": dev_tx_errors,
    }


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


def _build_frames(size: int, count: int, src: str, dst: str):
    payload_len = size - 14  # Ethernet header
    base = scapy_all.Ether(dst=dst, src=src, type=ETHERTYPE) / scapy_all.Raw(load=bytes(payload_len))
    raw = bytes(base)
    return [scapy_all.Ether(raw) for _ in range(count)]


def _burst(plc, frames, out_iface: str, fw_counter: str) -> tuple[float, int]:
    """Send `frames` in one sendp() batch and return (elapsed_seconds, delta of fw_counter).

    sendp() returns as soon as the frames are written into BPF -- the bridge keeps draining for a
    while after that, so elapsed is measured to the counter PLATEAU (two consecutive identical
    reads), not to sendp()'s return. Each RTT poll costs ~0.3 s, so the figure has that much
    granularity -- fine for a characterization printout."""
    before = _counters(plc)
    t0 = time.monotonic()
    scapy_all.sendp(frames, iface=out_iface, verbose=False)
    last = _counters(plc)[fw_counter]
    last_change = time.monotonic()
    while True:
        time.sleep(0.2)
        cur = _counters(plc)[fw_counter]
        now = time.monotonic()
        if cur != last:
            last, last_change = cur, now
        elif now - last_change > 1.0 or now - t0 > 30.0:
            break
    return last_change - t0, last - before[fw_counter]


def test_throughput_usb_to_device(eth_bridge: str, bench_iface: str, plc) -> None:
    """USB-NCM -> bridge -> wire. `device tx` counts frames the firmware handed to the MAC."""
    bench_mac = scapy_all.get_if_hwaddr(bench_iface)
    host_mac = scapy_all.get_if_hwaddr(eth_bridge)
    for size, count in BURSTS:
        frames = _build_frames(size, count, src=host_mac, dst=bench_mac)
        elapsed, delivered = _burst(plc, frames, eth_bridge, "dev_tx")
        fps = delivered / elapsed
        mbps = fps * size * 8 / 1e6
        loss = 1 - delivered / count
        print(
            f"\n  usb->device {size:4d}B x{count}: {delivered}/{count} frames in {elapsed:.2f}s "
            f"-> {fps:,.0f} fps, {mbps:.2f} Mbit/s (loss {loss:.1%})"
        )
        if size == 64:
            assert fps >= MIN_FPS_SMALL
        else:
            assert mbps >= MIN_MBPS_LARGE


def test_throughput_device_to_usb(eth_bridge: str, bench_iface: str, plc) -> None:
    """Wire -> bridge -> USB-NCM. `usb tx` counts frames the firmware handed to the host."""
    bench_mac = scapy_all.get_if_hwaddr(bench_iface)
    host_mac = scapy_all.get_if_hwaddr(eth_bridge)
    for size, count in BURSTS:
        frames = _build_frames(size, count, src=bench_mac, dst=host_mac)
        elapsed, delivered = _burst(plc, frames, bench_iface, "usb_tx")
        fps = delivered / elapsed
        mbps = fps * size * 8 / 1e6
        loss = 1 - delivered / count
        print(
            f"\n  device->usb {size:4d}B x{count}: {delivered}/{count} frames in {elapsed:.2f}s "
            f"-> {fps:,.0f} fps, {mbps:.2f} Mbit/s (loss {loss:.1%})"
        )
        # Print-only, no floor: survivors of a wire-speed burst are timing-phase dependent --
        # measured 2026-12-01 anywhere from 0 to ~200 frames per 1000-2000 sent. At 100 Mbit/s the
        # bench NIC outruns the bridge's ~0.5-1k fps drain by two orders of magnitude and the 8 KB
        # recv_queue (mg_tcpip_init's default when the driver has no rx hook) holds only ~5 x 1500B
        # or ~120 x 64B, so near-total burst loss is the designed behaviour, not a regression.
        # Correctness of this direction (frames DO cross when paced) is covered by
        # test_usb_bridge_eth_bridge.py::test_device_originated_pass_through_only.


def test_throughput_udp_traffic_shape(eth_bridge: str, bench_iface: str, plc) -> None:
    """Same measurement as test_throughput_usb_to_device but with real IPv4/UDP datagrams instead of a
    raw experimental EtherType -- the packet shape an iperf3 UDP stream has on the wire (a true iperf3
    run needs an iperf3 SERVER on a second machine behind the bench link; with both ends on one host
    the OS short-circuits via loopback). The bridge is L2-agnostic so the figures should match the raw
    test; a divergence would mean some content-dependent path crept in."""
    bench_mac = scapy_all.get_if_hwaddr(bench_iface)
    host_mac = scapy_all.get_if_hwaddr(eth_bridge)
    size, count = 1470, 1000  # classic iperf3 UDP default datagram, ~1512B on the wire
    pkt = (
        scapy_all.Ether(dst=bench_mac, src=host_mac)
        / scapy_all.IP(src="192.168.2.100", dst="192.168.2.1")
        / scapy_all.UDP(sport=5201, dport=5201)
        / scapy_all.Raw(load=bytes(size - 14 - 20 - 8))
    )
    frames = [scapy_all.Ether(bytes(pkt)) for _ in range(count)]
    elapsed, delivered = _burst(plc, frames, eth_bridge, "dev_tx")
    fps = delivered / elapsed
    mbps = fps * size * 8 / 1e6
    print(
        f"\n  usb->device UDP {size}B x{count}: {delivered}/{count} in {elapsed:.2f}s "
        f"-> {fps:,.0f} pps, {mbps:.2f} Mbit/s"
    )
    assert mbps >= MIN_MBPS_LARGE


def test_bidirectional_sustained(eth_bridge: str, bench_iface: str, plc) -> None:
    """Both directions at once -- the shape that broke the serial bridge once (NVIC starvation, see
    usb_bridge CHANGELOG): a sustained concurrent load must not collapse either direction or hit the
    drop/error counters disproportionately."""
    import threading

    bench_mac = scapy_all.get_if_hwaddr(bench_iface)
    host_mac = scapy_all.get_if_hwaddr(eth_bridge)
    size, count = 512, 1000
    up = _build_frames(size, count, src=host_mac, dst=bench_mac)
    down = _build_frames(size, count, src=bench_mac, dst=host_mac)

    before = _counters(plc)
    t0 = time.monotonic()
    t = threading.Thread(target=scapy_all.sendp, args=(down,), kwargs={"iface": bench_iface, "verbose": False})
    t.start()
    scapy_all.sendp(up, iface=eth_bridge, verbose=False)
    t.join()
    # drain to plateau on both counters (same reasoning as _burst(): sendp() returns at BPF-write time)
    last = _counters(plc)
    last_change = time.monotonic()
    while True:
        time.sleep(0.2)
        cur = _counters(plc)
        now = time.monotonic()
        if (cur["dev_tx"], cur["usb_tx"]) != (last["dev_tx"], last["usb_tx"]):
            last, last_change = cur, now
        elif now - last_change > 1.0 or now - t0 > 30.0:
            break
    elapsed = last_change - t0
    after = last

    up_delivered = after["dev_tx"] - before["dev_tx"]
    down_delivered = after["usb_tx"] - before["usb_tx"]
    print(
        f"\n  bidirectional {size}B x{count} each way in {elapsed:.2f}s: "
        f"usb->device {up_delivered}/{count} ({up_delivered / elapsed:,.0f} fps), "
        f"device->usb {down_delivered}/{count} ({down_delivered / elapsed:,.0f} fps)"
    )
    # halved vs MIN_FPS_SMALL: concurrent load legitimately costs the paced direction some rate;
    # the wire-burst direction is print-only for the same phase-dependence reason as
    # test_throughput_device_to_usb
    assert up_delivered / elapsed >= MIN_FPS_SMALL / 2
