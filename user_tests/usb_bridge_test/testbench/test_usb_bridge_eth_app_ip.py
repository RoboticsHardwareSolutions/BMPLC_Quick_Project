"""Host test of usb_bridge, Eth target in App mode's "ip" variant (`usb_bridge_echo eth ip`) --
../target/usb_bridge_echo.c's mongoose DHCP server layered on usb_bridge's App-mode data API, instead
of the raw-frame echo (echo_on_eth) test_usb_bridge_eth_app.py exercises.

Runs on BOTH BMPLC_M and BMPLC_XL, same as test_usb_bridge_eth_app.py (App mode never touches a
physical Ethernet MAC) -- but unlike that file, nothing here needs scapy/raw L2/`/dev/bpf*`: the host
gets a real IPv4 address via plain DHCP (standard macOS network stack, no privileges needed), and the
test talks to the device over `ping`/`ifconfig` subprocesses instead.

eth_net_start() (usb_bridge_echo.c) deliberately does NOT reuse tud_network_mac_address for mongoose's
ifp.mac -- confirmed on real hardware (2026-11-30) that macOS mirrors the device's USB-descriptor MAC
onto its own side of the NCM virtual link, so an ARP reply built with ifp.mac == that MAC comes back
with identical source/destination MAC and gets silently dropped by the host as a self-loop (DHCP still
works since it's broadcast and the loop check doesn't apply there). See that function's comment.

Exists specifically because of a real RAM tradeoff: this pulls the full mongoose TCP/IP+DHCP server
into the test firmware (RHS_HAL_ETH or RHS_SERVICE_USB_CDC_NET gate, see usb_bridge_echo.c and
CMakeLists.txt), which mallocs mg_tcpip_if/recv_queue/DHCP lease state out of the *same* FreeRTOS heap
pool everything else on the board shares -- a real risk specifically on BMPLC_M, whose `eth` profile
was already at 97%+ static RAM before this file's firmware support existed (see TODO.md's "Eth
(usb_bridge)" entry). test_free_heap_survives_dhcp_cycle below is the actual health check for that risk,
not just a connectivity nice-to-have -- if it (or the ping test) ever fails specifically on BMPLC_M
with a free-heap number trending toward 0, that is the "pull Eth support back off BMPLC_M entirely"
signal, not something to paper over.

    USB_BRIDGE_PORT=... JLINK_SERIAL=... MCU=... uv run pytest user_tests/usb_bridge_test/testbench/test_usb_bridge_eth_app_ip.py -v
"""

from __future__ import annotations

import re
import subprocess
from typing import Iterator

import pytest

import usb_bridge_hw as hw

pytestmark = [hw.requires_hw, pytest.mark.profile_eth]

# usb_bridge_echo.c's echo_state(): first line is always "free heap: %lu, min free heap: %lu"
# regardless of whether a bridge is running -- see that function's comment for why.
_HEAP_RE = re.compile(r"free heap: (\d+), min free heap: (\d+)")

# Below this, treat it as a real risk signal rather than "fine, just tight" -- arbitrary but
# deliberately generous: FreeRTOS heap_4 fragments, and a few hundred bytes of slack is not a
# healthy margin on a board already this close to its ceiling.
MIN_HEALTHY_FREE_HEAP = 1024


def _heap(out: str) -> tuple[int, int]:
    m = _HEAP_RE.search(out)
    assert m, f"could not parse free heap from {out!r}"
    return int(m.group(1)), int(m.group(2))


def _device_ip() -> str:
    """USB_BRIDGE_ECHO_ETH_IP is a CMake compile-time string (toolchains/plc_m.cmake /
    plc_xl.cmake's RHS_USB_CDC_NET_IP) baked into the firmware -- not discoverable at runtime over
    RTT, so this mirrors the same default rather than re-deriving it. If RHS_USB_CDC_NET_IP is ever
    overridden at configure time, update this to match."""
    return "192.168.3.100"


@pytest.fixture(scope="module", autouse=True)
def eth_ip(plc) -> Iterator[str]:
    iface = hw.eth_ip_start(plc)
    try:
        yield iface
    finally:
        hw.eth_echo_stop(plc)


def test_dhcp_assigns_real_ipv4(eth_ip: str) -> None:
    ip = hw.eth_wait_for_ipv4(eth_ip)
    assert ip.startswith("192.168."), f"expected the configured USB_BRIDGE_ECHO_ETH_IP subnet, got {ip}"


def test_ping_device(eth_ip: str) -> None:
    hw.eth_wait_for_ipv4(eth_ip)  # host must have a lease before the device side will answer ARP
    device_ip = _device_ip()
    result = subprocess.run(["ping", "-c", "5", "-t", "10", device_ip], capture_output=True, text=True)
    assert result.returncode == 0, f"ping {device_ip} failed:\n{result.stdout}\n{result.stderr}"
    assert "0.0% packet loss" in result.stdout or "0% packet loss" in result.stdout, result.stdout


def test_free_heap_survives_dhcp_cycle(eth_ip: str, plc) -> None:
    """The actual RAM-risk health check (see module docstring) -- not just "did it start", but "is
    there still real headroom after mongoose's mg_tcpip_if/recv_queue/DHCP state actually allocated
    and a real DHCP exchange ran" (test_dhcp_assigns_real_ipv4/test_ping_device, via fixture ordering
    -- pytest runs this module's tests in definition order, both already executed by the time this
    one does)."""
    free_heap, min_free_heap = _heap(plc.run_until("usb_bridge_echo state", "free heap:"))
    assert free_heap > MIN_HEALTHY_FREE_HEAP, (
        f"free heap only {free_heap} bytes after eth ip + DHCP -- see this file's module docstring: "
        f"on BMPLC_M this is the signal to drop Eth App support from that board entirely, not to lower "
        f"this threshold"
    )
    assert min_free_heap > 0, f"heap watermark hit {min_free_heap} -- a malloc() somewhere already failed"
