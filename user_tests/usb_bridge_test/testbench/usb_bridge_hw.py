"""Shared hardware access for the usb_bridge host tests (App, Bridge, Both/BridgeApp).

The board runs firmware with RHS_TEST_USB_BRIDGE_APP ON (target/usb_bridge_echo.c) for App/Both-mode tests, or is
driven directly through the production `usb` CLI (thirdparty/rhs/applications/services/usb_bridge/usb_bridge_cli.c)
for pure Bridge-mode tests. Either way the tests exchange RTT commands through the root conftest's `plc` fixture,
so they need the J-Link too.

On the HIL stand (PLC_TYPE set), the PLC's own CDC port is resolved deterministically by `usb_location`
(testbench.toml's `[targets.<key>].usb_location`, an IOKit locationID) via the io_hub daemon's
TB_OP_RESOLVE_USB_LOCATION, exactly like the bench's own `[iface.*]` adapters are resolved -- see
`plc_cdc_port()`/`canbus_port()` below. There is deliberately no before/after USB-device-list diffing: it's
racy against stale nodes from a crashed prior session and gives no story for telling "still enumerating" apart
from "never came up". A board on the desk (JLINK_SERIAL+MCU, no io_hub) has no usb_location to resolve against,
so `USB_BRIDGE_PORT` must be given as an explicit literal /dev path there.

    USB_BRIDGE_PORT  explicit /dev/cu.* path -- desk mode only (see above); ignored on the HIL stand

and, as for every test using `plc` (root conftest.py), either the HIL stand (power and USB of the PLC through the
io_hub coils)

    PLC_TYPE         BMPLC_M | BMPLC_XL, J-Link serial and MCU from testbench.toml; PLC_BIN flashes first

or a board on the desk

    JLINK_SERIAL     J-Link serial number
    MCU              J-Link device name, e.g. STM32G0B1KC

Without them every test is skipped. No VID/PID auto-detection: other firmware uses the same VID/PID.
"""

from __future__ import annotations

import os
import re
import sys
import time
import tomllib
from pathlib import Path
from typing import Iterator

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "testbench" / "io_hub" / "client" / "python"))

from conftest import DEFAULT_CONFIG_PATH, hil_available  # noqa: E402
from testbench_client import (  # noqa: E402
    TB_IFACE_CANBUS,
    TB_IFACE_RS232,
    TB_IFACE_RS422,
    TB_IFACE_RS485,
    TestbenchClient,
)

PORT_SETTING = os.environ.get("USB_BRIDGE_PORT")  # desk mode only, see module docstring
PLC_TYPE = os.environ.get("PLC_TYPE")
MCU = os.environ.get("MCU")
TESTBENCH_CONFIG = Path(os.environ.get("TESTBENCH_CONFIG", DEFAULT_CONFIG_PATH))

_TARGET_KEYS = {"BMPLC_M": "plc_m", "BMPLC_XL": "plc_xl"}

# Current PLC CDC port path -- resolved by _start_and_discover_port() on the stand (usb_location) or taken
# verbatim from USB_BRIDGE_PORT on the desk.
PORT = PORT_SETTING


def _configured_usb_location() -> int:
    """PLC_TYPE's own [targets.<key>].usb_location from testbench.toml, or 0 if PLC_TYPE isn't a stand
    target or the config doesn't have it filled in yet. Only used for the requires_hw gate at collection
    time -- desk mode (JLINK_SERIAL+MCU) has no usb_location concept at all, it relies on USB_BRIDGE_PORT."""
    target_key = _TARGET_KEYS.get(PLC_TYPE or "")
    if not target_key:
        return 0
    try:
        with open(TESTBENCH_CONFIG, "rb") as f:
            toml = tomllib.load(f)
    except OSError:
        return 0
    return int(toml.get("targets", {}).get(target_key, {}).get("usb_location", 0) or 0)


def _target_usb_location(io_config) -> int:
    """io_config's own usb_location, read straight from testbench.toml -- raises if the HIL stand's
    config doesn't have [targets.<key>].usb_location filled in (see testbench.toml's TODO placeholders)."""
    target_key = io_config.target_key
    with open(io_config.config_path, "rb") as f:
        toml = tomllib.load(f)
    location = toml.get("targets", {}).get(target_key, {}).get("usb_location")
    if not location:
        raise RuntimeError(
            f"testbench.toml's [targets.{target_key}] has no usb_location set -- measure it on the stand "
            "(ioreg -p IOUSB -l | grep -i locationID) and fill it in"
        )
    return int(location)


requires_rtt = pytest.mark.skipif(
    not hil_available(),
    reason="usb_bridge tests need RTT: set PLC_TYPE (HIL stand) or JLINK_SERIAL and MCU",
)

requires_hw = pytest.mark.skipif(
    not ((PORT_SETTING or _configured_usb_location()) and hil_available()),
    reason="usb_bridge App tests need a board with RHS_TEST_USB_BRIDGE_APP: on the HIL stand set PLC_TYPE with "
    "[targets.<key>].usb_location filled in testbench.toml; on the desk set USB_BRIDGE_PORT and "
    "JLINK_SERIAL+MCU",
)

PORT_TIMEOUT_S = 8.0
STOP_TIMEOUT_S = 20.0  # stopping joins the USB and bridge threads
ENUMERATION_SETTLE_S = 0.5


def _wait(predicate, timeout: float, what: str) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.05)
    raise TimeoutError(f"{what} in {timeout} s")


def plc_cdc_port(tb_client: TestbenchClient, usb_location: int, timeout: float = PORT_TIMEOUT_S) -> str:
    """Poll the daemon's TB_OP_RESOLVE_USB_LOCATION until the PLC's own CDC port enumerates at
    `usb_location` (set by whichever bridge just started) -- the stand-side replacement for
    diffing /dev/cu.usbmodem* snapshots."""
    resolved: dict[str, str] = {}

    def _check() -> bool:
        path = tb_client.resolve_usb_location(usb_location)
        if path is None:
            return False
        resolved["path"] = path
        return True

    _wait(_check, timeout, f"no device at usb_location 0x{usb_location:x}")
    return resolved["path"]


def _wait_port_gone(tb_client: TestbenchClient, usb_location: int, timeout: float = PORT_TIMEOUT_S) -> None:
    _wait(
        lambda: tb_client.resolve_usb_location(usb_location) is None,
        timeout,
        f"usb_location 0x{usb_location:x} did not disappear",
    )


def _start_and_discover_port(plc, io_config, request: pytest.FixtureRequest, start_cmd: str, started_marker: str) -> None:
    """Run `start_cmd` over RTT, assert it reports `started_marker`, then resolve the PLC's own CDC port:
    via usb_location on the HIL stand, or wait for the literal USB_BRIDGE_PORT path to appear on the desk."""
    global PORT
    out = plc.run_until(start_cmd, started_marker)
    assert started_marker in out, out
    if io_config.stand:
        tb_client = request.getfixturevalue("tb_client")
        PORT = plc_cdc_port(tb_client, _target_usb_location(io_config))
    else:
        assert PORT_SETTING, "desk mode needs an explicit USB_BRIDGE_PORT (no usb_location on the desk)"
        _wait(lambda: os.path.exists(PORT), PORT_TIMEOUT_S, f"{PORT} did not appear")
    time.sleep(ENUMERATION_SETTLE_S)


def _stop_and_wait_port_gone(plc, io_config, request: pytest.FixtureRequest, stop_cmd: str) -> None:
    out = plc.run_until(stop_cmd, "stopped", timeout=STOP_TIMEOUT_S)
    assert "stopped" in out, out
    if io_config.stand:
        tb_client = request.getfixturevalue("tb_client")
        _wait_port_gone(tb_client, _target_usb_location(io_config))
    else:
        _wait(lambda: not os.path.exists(PORT), PORT_TIMEOUT_S, f"{PORT} did not disappear")


def echo_start(plc, target: str, io_config, request: pytest.FixtureRequest) -> None:
    _start_and_discover_port(plc, io_config, request, f"usb_bridge_echo {target}", f"started {target}")


def echo_stop(plc, io_config, request: pytest.FixtureRequest) -> None:
    _stop_and_wait_port_gone(plc, io_config, request, "usb_bridge_echo stop")


def echo_start_can_both(plc, io_config, request: pytest.FixtureRequest) -> None:
    _start_and_discover_port(plc, io_config, request, "usb_bridge_echo can both", "started can both")


def echo_start_serial_both(plc, target: str, io_config, request: pytest.FixtureRequest) -> None:
    """Start usb_bridge_echo in Both/BridgeApp mode for a serial target (rs232/rs485/rs422)."""
    cmd = f"usb_bridge_echo {target} both"
    _start_and_discover_port(plc, io_config, request, cmd, f"started {target} both")


def bridge_start(
    plc, target: str, mode: str, io_config, request: pytest.FixtureRequest, baud: int | None = None
) -> None:
    """Start the **production** `usb {target} {mode}` CLI bridge (not the usb_bridge_echo test tool)."""
    cmd = f"usb {target} {mode}" + (f" {baud}" if baud else "")
    _start_and_discover_port(plc, io_config, request, cmd, f"started {target} {mode}")


def bridge_stop(plc, io_config, request: pytest.FixtureRequest) -> None:
    _stop_and_wait_port_gone(plc, io_config, request, "usb stop")


def canbus_port(tb_client: TestbenchClient) -> str | None:
    """The bench's [iface.canbus] adapter path (a CANable 2.0, slcan/Lawicel-style over a USB-CDC virtual
    COM port -- see testbench/testbench.toml's [iface.canbus]), or None if it's not currently detected."""
    present, path = tb_client.iface_available(TB_IFACE_CANBUS)
    return path if present else None


def rs232_bench_port(tb_client: TestbenchClient) -> str | None:
    """The bench's [iface.rs232] adapter path, or None if it's not currently detected."""
    present, path = tb_client.iface_available(TB_IFACE_RS232)
    return path if present else None


def rs485_bench_port(tb_client: TestbenchClient) -> str | None:
    """The bench's [iface.rs485] adapter path, or None if it's not currently detected."""
    present, path = tb_client.iface_available(TB_IFACE_RS485)
    return path if present else None


def rs422_bench_port(tb_client: TestbenchClient) -> str | None:
    """The bench's [iface.rs422] adapter path, or None if it's not currently detected. RS422 only exists on
    BMPLC_M -- see usb_bridge.h's UsbBridgeTargetRs422 and rhs_hal_serial.h's RHSHalSerialIdRS422."""
    present, path = tb_client.iface_available(TB_IFACE_RS422)
    return path if present else None


BENCH_PORT_BY_CHANNEL = {
    "rs232": rs232_bench_port,
    "rs485": rs485_bench_port,
    "rs422": rs422_bench_port,
}


def recv_frames(bus, count: int, timeout: float) -> list:
    """Collect up to `count` CAN frames from `bus` within `timeout` seconds (python-can Bus)."""
    frames = []
    deadline = time.monotonic() + timeout
    while len(frames) < count and time.monotonic() < deadline:
        msg = bus.recv(0.1)
        if msg is not None:
            frames.append(msg)
    return frames


# ------------------------------- Eth target (USB NCM, no CDC port) -------------------------------
#
# usb_bridge's Eth target has no CDC-ACM port at all -- its USB side is a USB-NCM network interface,
# which the host OS enumerates as a *network interface* (`en*` on macOS), not a `/dev/cu.*` node. So
# none of PORT/_start_and_discover_port/usb_location above applies; discovery below is by the
# firmware's own deterministic MAC via scapy, lazily imported (not at module import time -- the
# CAN/serial test files that merely `import usb_bridge_hw` should not be forced to have scapy
# installed just because this module also carries Eth helpers; same reasoning as `can`/`serial` being
# `pytest.importorskip()`'d per test file instead of imported here).

ETH_FIRMWARE_MAC = "00:02:84:6a:96:00"
"""tud_network_mac_address with byte [5] forced to 0 (rhs_hal_cdc_net.c / usb_bridge_eth.c) -- the MAC
usb_bridge's Eth target always enumerates with. usb_cdc_net's own usb_cdc_net_start() is the only other
thing that ever set this at runtime, and nothing calls it any more (user_apps/cdc_net_hello_rhs is out
of the build, see user_apps/CMakeLists.txt), so this MAC is unambiguously usb_bridge's Eth target."""

ETH_IFACE: str | None = None  # host interface name for the PLC's Eth target, set by
# _start_and_discover_eth_iface(); None until a test starts it.


def eth_find_iface(mac: str, timeout: float = PORT_TIMEOUT_S) -> str:
    """Poll the host's network interfaces until one reports hardware address `mac` -- the Eth-target
    analogue of plc_cdc_port()'s usb_location resolution, by MAC instead of IOKit location.

    conf.ifaces.reload() on every check, not get_if_list() alone: scapy.interfaces.get_if_list() just
    returns list(conf.ifaces.keys()) -- a snapshot taken once (at scapy.all's import, i.e. before the
    PLC's USB-NCM interface ever enumerates) and never refreshed on its own. Without the explicit
    reload a newly-enumerated interface is invisible here no matter how long the timeout is."""
    from scapy.all import conf, get_if_hwaddr

    found: dict[str, str] = {}

    def _check() -> bool:
        conf.ifaces.reload()
        for name in conf.ifaces.keys():
            try:
                if get_if_hwaddr(name).lower() == mac.lower():
                    found["name"] = name
                    return True
            except Exception:
                continue
        return False

    _wait(_check, timeout, f"no interface with MAC {mac} appeared")
    return found["name"]


def _start_and_discover_eth_iface(plc, start_cmd: str, started_marker: str) -> str:
    """Like _start_and_discover_port(), but for the Eth target -- see the module section comment."""
    global ETH_IFACE
    out = plc.run_until(start_cmd, started_marker)
    assert started_marker in out, out
    ETH_IFACE = eth_find_iface(ETH_FIRMWARE_MAC)
    time.sleep(ENUMERATION_SETTLE_S)
    return ETH_IFACE


ETH_IFACE_GONE_TIMEOUT_S = PORT_TIMEOUT_S
"""eth_backend_stop() (usb_bridge_eth.c) now calls rhs_hal_usb_reinit() + tusb_init() after restoring
the previous USB interface -- a real disconnect/re-enumerate cycle, same as eth_backend_start() already
did when switching onto Eth. Before that fix, this had to be 150s: tusb_deinit(0) alone doesn't toggle
D+/D- on this platform, so the host never saw an explicit disconnect and fell back to a "stopped
responding" timeout anywhere from ~30s to over 90s (measured on BMPLC_M, 2026-11-30). After the fix,
measured gone in ~1.2s -- same ballpark as PORT_TIMEOUT_S, reused here rather than inventing a new
constant. usb_cdc_net_stop() (usb_cdc_net.c) has the identical pre-fix omission -- not touched (nothing
calls it any more, see user_apps/CMakeLists.txt), but worth the same fix if it's ever revived."""


def _stop_eth_and_wait_iface_gone(plc, stop_cmd: str) -> None:
    from scapy.all import conf

    def _gone() -> bool:
        conf.ifaces.reload()  # see eth_find_iface()'s docstring -- same stale-cache reasoning
        return ETH_IFACE not in conf.ifaces.keys()

    out = plc.run_until(stop_cmd, "stopped", timeout=STOP_TIMEOUT_S)
    assert "stopped" in out, out
    if ETH_IFACE is not None:
        _wait(_gone, ETH_IFACE_GONE_TIMEOUT_S, f"{ETH_IFACE} did not disappear")


DHCP_TIMEOUT_S = 15.0
"""ARP probe + DHCP DISCOVER/OFFER/REQUEST/ACK needs more slack than PORT_TIMEOUT_S's plain USB
enumeration wait."""


def eth_ip_start(plc) -> str:
    """Start usb_bridge_echo's Eth target in "ip" mode (`usb_bridge_echo eth ip`): a mongoose DHCP
    server layered on usb_bridge's App-mode data API instead of the raw-frame echo (echo_on_eth) --
    so host tests get a real IPv4 address via plain DHCP and can use ping/sockets instead of scapy's
    raw L2 (which needs /dev/bpf* access -- see eth_wait_for_ipv4()'s docstring for why this mode
    exists). Teardown is eth_echo_stop() -- the stop command and interface-gone wait are identical."""
    return _start_and_discover_eth_iface(plc, "usb_bridge_echo eth ip", "started eth ip")


def eth_wait_for_ipv4(iface: str, timeout: float = DHCP_TIMEOUT_S) -> str:
    """Poll `ifconfig <iface>` (plain subprocess, no scapy/BPF) until it reports an IPv4 address that
    is NOT a 169.254.0.0/16 self-assigned (APIPA) fallback -- i.e. a real DHCP lease actually came
    from usb_bridge_echo.c's mongoose DHCP server, not just macOS giving up and self-assigning after
    its own ~60s timeout (which would be a silent false pass if not excluded)."""
    import re
    import subprocess

    found: dict[str, str] = {}

    def _check() -> bool:
        out = subprocess.run(["ifconfig", iface], capture_output=True, text=True, check=False).stdout
        m = re.search(r"inet (\d+\.\d+\.\d+\.\d+) ", out)
        if m and not m.group(1).startswith("169.254."):
            found["ip"] = m.group(1)
            return True
        return False

    _wait(_check, timeout, f"{iface} never got a real (non-APIPA) DHCP lease")
    return found["ip"]


DEVICE_LINK_SETTLE_S = 30.0
"""Timeout for _wait_eth_link_up() below -- not a fixed sleep. Bridge/Both actually use the device MAC,
so a test that sends device-bound traffic before eth_poll() first sees MG_TCPIP_STATE_UP just counts
device_tx_errors (eth_send()'s `else` branch). The time to MG_TCPIP_STATE_UP is PHY autonegotiation
against whatever the bench is wired to, which varies a lot with the switch/port (seconds), so this
polls usb_bridge_eth_link_up() (via `state`'s `link:` field) instead of guessing a duration; 30s is
generous slack, not a tuned bound."""

_LINK_UP_RE = re.compile(r"link:\s*1\b")


def _wait_eth_link_up(plc, state_cmd: str, timeout: float = DEVICE_LINK_SETTLE_S) -> None:
    """Poll `state_cmd` (usb_bridge_echo's own `state`, or production `usb state`) until its `link:`
    field (usb_bridge_eth_link_up(), usb_bridge.h) reads 1 -- see DEVICE_LINK_SETTLE_S for why this
    polls instead of sleeping a fixed duration."""
    deadline = time.monotonic() + timeout
    last = ""
    while time.monotonic() < deadline:
        last = plc.run(state_cmd)
        if _LINK_UP_RE.search(last):
            return
        time.sleep(0.5)
    raise TimeoutError(f"eth device link never came up in {timeout}s, last `{state_cmd}`:\n{last}")


def eth_echo_start(plc, mode: str) -> str:
    """Start usb_bridge_echo's Eth target: `mode="app"` (App) or `mode="both"` (Both/BridgeApp).
    Returns the host interface name (also cached in ETH_IFACE)."""
    cmd = "usb_bridge_echo eth both" if mode == "both" else "usb_bridge_echo eth"
    marker = "started eth both" if mode == "both" else "started eth"
    iface = _start_and_discover_eth_iface(plc, cmd, marker)
    if mode == "both":
        _wait_eth_link_up(plc, "usb_bridge_echo state")
    return iface


def eth_echo_stop(plc) -> None:
    _stop_eth_and_wait_iface_gone(plc, "usb_bridge_echo stop")


def eth_bridge_start(plc, mode: str) -> str:
    """Start the **production** `usb eth {mode}` CLI bridge (not the usb_bridge_echo test tool) --
    `mode` is usb_bridge's own mode name: "bridge"/"app"/"both"."""
    iface = _start_and_discover_eth_iface(plc, f"usb eth {mode}", f"started eth {mode}")
    if mode in ("bridge", "both"):
        _wait_eth_link_up(plc, "usb state")
    return iface


def eth_bridge_stop(plc) -> None:
    _stop_eth_and_wait_iface_gone(plc, "usb stop")


def eth_bench_iface() -> str | None:
    """The bench's [iface.eth] interface name (testbench.toml), or None if the section/key is missing
    or the named interface isn't currently present on this host (scapy.get_if_list()) -- read directly
    via tomllib, not through TestbenchClient/io_hub: this is a fixed Ethernet port on the Mac stand
    itself (built-in or a permanently-attached USB adapter), not a hot-pluggable USB-serial dongle that
    needs usb_location's dynamic resolution -- see testbench.toml's [iface.eth] comment."""
    from scapy.all import conf

    try:
        with open(TESTBENCH_CONFIG, "rb") as f:
            toml = tomllib.load(f)
    except OSError:
        return None
    name = toml.get("iface", {}).get("eth", {}).get("interface")
    conf.ifaces.reload()  # see eth_find_iface()'s docstring -- same stale-cache reasoning
    if not name or name not in conf.ifaces.keys():
        return None
    return name
