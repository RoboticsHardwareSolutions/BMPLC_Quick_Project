"""HIL stress test of usb_bridge's CAN Bridge mode on BMPLC_XL using a SECOND PHYSICAL BOARD
(BMPLC_M, flashed with TEST_PROFILE=can) as a true wire-rate CAN traffic generator/sink via its
`can_hal txflood` RTT CLI command (user_tests/can_hal_test/target/can_hal_test.c) -- a bounded
per-frame retry with NO RTT round-trip between frames, unlike every other traffic source in this
test suite (python-can over a USB-CDC/slcan hop, inherently paced by host scheduling + ASCII
framing). `txflood` is NOT the pre-existing `txburst`: `txburst` tries each mailbox exactly once
and (confirmed by measurement) races through a large `count` in microseconds with a real listener
on the bus, landing only the first ~3 frames -- see txflood's own docstring in can_hal_test.c for
why a new command was needed rather than changing txburst (test_tx_mailbox_overflow depends on its
current no-retry behavior).

Why this file exists: test_usb_bridge_can_bridge_stress.py's own docstring already flags that its
measurements go through TWO independent USB-CDC hops (the PLC's own CDC port, and the bench's
[iface.canbus] adapter's CDC port), so a low measured frame rate there can't be attributed to the
bridge vs. the host/adapter pacing. This file decouples that:

- test_hal_generator_saturates_bridge / test_hal_generator_sustained_load: BMPLC_M injects frames
  directly onto the shared physical bus (no USB-CDC hop on the generator side at all -- just RTT to
  issue one `txflood` command), BMPLC_XL's bridge receives them on its own CAN1 and forwards them
  over its OWN CDC port to the host (`plc_bus`, exactly like test_usb_bridge_can_bridge.py). Only
  ONE USB-CDC hop is on the measured path here -- CANable2 is not involved at all, isolating the
  bridge's own forwarding ceiling from the bench's adapter entirely.
- test_canable_adapter_isolated_ceiling: the same BMPLC_M generator feeds the bus while BMPLC_XL's
  bridge is NOT running (BMPLC_M + CANable2 are two active nodes, enough for ACK without it) -- the
  only measured hop is the bench's CANable 2.0 adapter's own CAN-to-USB-CDC forwarding. This is the
  number needed to know whether that adapter's stock firmware (confirmed via its actual USB
  descriptor on this stand to be github.com/normaldotcom/canable2.git, an STM32G431-based slcan
  fork -- NOT RoboticsHardwareSolutions/canable-fw as first assumed) is itself a confound in every
  OTHER test in this suite that uses it as a second CAN node.

All three PLC_M/PLC_XL/CANable2 nodes are confirmed to sit on one physical CAN bus segment on this
stand, so BMPLC_M needs no new wiring to play this role.

- test_data_overrun_flag_not_latched_forever / test_bus_error_reported_and_recovers_via_slcan: the
  SLCAN `F` status command (bit 3 DATA_OVERRUN, bit 7 BUS_ERROR) and post-error recovery had NO
  existing coverage through usb_bridge/SLCAN at all -- user_tests/can_hal_test/testbench/
  test_can_hal.py's test_tx_mailbox_overflow/test_bus_off_via_duplicate_id/test_rx_queue_overflow
  exercise the identical mechanisms, but drive rhs_hal_can DIRECTLY via the `can_hal` RTT CLI, never
  through the bridge. BMPLC_M is reused here as a real traffic generator/collider to induce a
  genuine software-queue overrun and a genuine CAN bit error respectively, then the bridge's own `F`
  response and continued-forwarding behavior afterward are checked through plc_bus -- not assumed
  from the C source.

Architecture note -- why the generator is a SEPARATE PROCESS, not a second fixture object in this
pytest session: confirmed on real hardware that this J-Link DLL build does not support two
independently open `pylink.JLink()` connections live in one process at once (the second can't even
see the emulator the first already holds; closing one while a second bare object merely existed
was observed to segfault the interpreter -- see testbench/pyhil/jlink.py's
avoid_multi_emulator_prompt() docstring for the exact failure mode and its fix). Two separate OS
processes, each with exactly one J-Link connection, work fine side by side. See
can_hal_generator_proc.py for the subprocess and its stdin/stdout JSON protocol.

    PLC_TYPE=BMPLC_XL PLC_BIN=build/bmplc_xl-can/bmplc.bin \
        uv run pytest user_tests/usb_bridge_test/testbench/test_usb_bridge_can_bridge_hal_load.py -v -s
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
import tomllib
from pathlib import Path
from typing import Iterator

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "testbench" / "io_hub" / "client" / "python"))

import usb_bridge_hw as hw  # noqa: E402
from conftest import DEFAULT_CONFIG_PATH  # noqa: E402
from testbench.pyhil.jlink import avoid_multi_emulator_prompt, disable_jlink_dialogs  # noqa: E402

can = pytest.importorskip("can")

# Both boards' J-Links are physically attached together for every test in this module -- apply the
# multi-emulator fixes in THIS (XL's) process too, not just inside can_hal_generator_proc.py.
disable_jlink_dialogs()
avoid_multi_emulator_prompt()

pytestmark = [pytest.mark.skipif(
    os.environ.get("PLC_TYPE") != "BMPLC_XL",
    reason="needs the HIL stand's second board (BMPLC_M) as a wire-rate generator; BMPLC_XL only, "
    "same as the rest of this suite's CAN Bridge E2E tests",
), pytest.mark.profile_can]

BITRATE = 1000000  # the fastest standard SLCAN rate -- the worst case for "short frames at high speed"
GENERATOR_TARGET_KEY = "plc_m"
GENERATOR_SHORT = "M"
GENERATOR_BIN_DEFAULT = REPO_ROOT / "build" / "bmplc_m-can" / "bmplc.bin"
GENERATOR_PROC = Path(__file__).resolve().parent / "can_hal_generator_proc.py"
RX_TIMEOUT_S = 1.0
GENERATOR_READY_TIMEOUT_S = 30.0

_TXFLOOD_RE = re.compile(r"ok=(\d+)\s+failed=(\d+)\s+tx_ovfs=(\d+)\s+elapsed_ms=(\d+)")
_USB_STATE_RE = re.compile(
    r"usb rx: (\d+), tx: (\d+), tx drops: (\d+)\s*"
    r"device rx: (\d+), rx drops: (\d+), tx: (\d+), tx errors: (\d+), errors: (\d+)"
)


def _usb_state(plc) -> dict[str, int]:
    out = plc.run_until("usb state", "app rx")
    m = _USB_STATE_RE.search(out)
    assert m, f"unexpected 'usb state' output: {out!r}"
    keys = (
        "usb_rx", "usb_tx", "usb_tx_drops",
        "device_rx", "device_rx_drops", "device_tx", "device_tx_errors", "device_errors",
    )
    return dict(zip(keys, (int(g) for g in m.groups())))


class GeneratorProc:
    """Thin client for can_hal_generator_proc.py's stdin/stdout JSON protocol -- see that file's
    module docstring. Exposes just enough of PlcRtt's shape (`run`) for this module's helpers."""

    def __init__(self, proc: subprocess.Popen):
        self._proc = proc

    def _request(self, cmd: str, timeout: float, expect: str | None) -> str:
        req: dict = {"cmd": cmd, "timeout": timeout}
        if expect:
            req["expect"] = expect
        assert self._proc.stdin is not None and self._proc.stdout is not None
        self._proc.stdin.write(json.dumps(req) + "\n")
        self._proc.stdin.flush()
        line = self._proc.stdout.readline()
        if not line:
            raise RuntimeError(f"generator process exited unexpectedly (returncode={self._proc.poll()})")
        reply = json.loads(line)
        if not reply.get("ok", True):
            raise RuntimeError(f"generator command {cmd!r} failed: {reply.get('error')}")
        return reply.get("text", "")

    def run(self, cmd: str, timeout: float = 5.0) -> str:
        return self._request(cmd, timeout, expect=None)

    def run_until(self, cmd: str, expect: str, timeout: float = 5.0) -> str:
        return self._request(cmd, timeout, expect=expect)

    def quit(self, wait_timeout: float = 10.0) -> None:
        if self._proc.poll() is not None:
            return
        try:
            assert self._proc.stdin is not None
            self._proc.stdin.write(json.dumps({"cmd": "__quit__"}) + "\n")
            self._proc.stdin.flush()
        except (BrokenPipeError, OSError):
            pass
        try:
            self._proc.wait(timeout=wait_timeout)
        except subprocess.TimeoutExpired:
            self._proc.kill()
            self._proc.wait(timeout=5.0)


def _txflood(
    generator: GeneratorProc,
    count: int,
    can_id: int,
    timeout: float,
    ext: bool = False,
    rtr: bool = False,
    dlc: int = 0,
) -> tuple[int, int, int, int]:
    """ok, failed, tx_ovfs, elapsed_ms -- see txflood's own docstring in can_hal_test.c. Uses
    run_until(expect="ok=") rather than plain run(): with no/slow listener the CAN0 error-log burst
    from unacked frames can out-wait run()'s quiet-period cutoff and return before the actual
    result line ever arrives."""
    out = generator.run_until(
        f"can_hal txflood {count} {can_id:x} {int(ext)} {int(rtr)} {dlc}", expect="ok=", timeout=timeout
    )
    m = _TXFLOOD_RE.search(out)
    assert m, f"unexpected 'can_hal txflood' output: {out!r}"
    return int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))


def _approx_frame_bits(ext: bool, rtr: bool, dlc: int) -> int:
    """Rough classic-CAN bit count (arbitration+control+data+CRC+ACK+EOF+IFS) with an approximate
    20% worst-case bit-stuffing allowance -- informational only, same spirit as the existing stress
    suite's own "why the real bottleneck is almost certainly not the CAN bus itself" aside. Not a
    precise fixed-point calculation, just enough to sanity-check measured fps against bus physics
    per frame shape."""
    arb_control = 39 if ext else 19  # SOF+ID(+SRR+IDE for ext)+RTR+r0(+r1)+DLC
    data_bits = 0 if rtr else dlc * 8
    tail = 15 + 1 + 2 + 7 + 3  # CRC + CRC delim + ACK slot + ACK delim + EOF + IFS
    return int((arb_control + data_bits + tail) * 1.2)


# ------------------------------------------------------------------ fixtures


@pytest.fixture(scope="module")
def plc_m_generator(tb_client) -> Iterator[GeneratorProc]:
    """BMPLC_M (TEST_PROFILE=can), flashed/RTT-connected in its own OS process -- see this
    module's docstring for why. `tb_client` (root conftest.py, session-scoped) is not board-
    specific, so driving BMPLC_M's own USB_PLC_M coil from it alongside BMPLC_XL's own
    plc_power-driven coils is safe."""
    config_path = Path(os.environ.get("TESTBENCH_CONFIG", DEFAULT_CONFIG_PATH))
    with open(config_path, "rb") as f:
        toml = tomllib.load(f)
    target = toml.get("targets", {}).get(GENERATOR_TARGET_KEY, {})
    serial_str = str(target.get("jlink_serial", ""))
    mcu = target.get("mcu")
    assert mcu, f"testbench.toml's [targets.{GENERATOR_TARGET_KEY}] has no mcu set"

    bin_path = Path(os.environ.get("GENERATOR_BIN", str(GENERATOR_BIN_DEFAULT)))
    assert bin_path.exists(), f"generator firmware not built: {bin_path} (task build PLC_TYPE=BMPLC_M PROFILE=can)"

    from testbench_client import TestbenchLabels  # noqa: E402

    labels = TestbenchLabels.load(config_path)
    usb_coil = f"USB_PLC_{GENERATOR_SHORT}"
    mask, value = labels.build_coil_request({usb_coil: True})
    tb_client.set_coils_mask(mask, value)
    time.sleep(3.0)  # boot settle, same order of magnitude as conftest.py's PLC_BOOT_SETTLE_S

    proc = subprocess.Popen(
        [sys.executable, str(GENERATOR_PROC), serial_str, mcu, str(bin_path)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1,
    )
    generator = GeneratorProc(proc)

    try:
        line = proc.stdout.readline() if proc.stdout else ""
        if not line:
            stderr = proc.stderr.read() if proc.stderr else ""
            pytest.fail(f"generator process produced no output at all (returncode={proc.poll()}).\nstderr:\n{stderr}")
        ready = json.loads(line)
        if not ready.get("ready"):
            pytest.fail(f"generator process failed to start: {ready.get('error')}")
    except BaseException:
        generator.quit()
        mask, value = labels.build_coil_request({usb_coil: False})
        tb_client.set_coils_mask(mask, value)
        raise

    try:
        yield generator
    finally:
        generator.quit()
        mask, value = labels.build_coil_request({usb_coil: False})
        tb_client.set_coils_mask(mask, value)


@pytest.fixture
def generator_can(plc_m_generator: GeneratorProc) -> Iterator[GeneratorProc]:
    out = plc_m_generator.run_until(f"can_hal init {BITRATE}", "started", timeout=GENERATOR_READY_TIMEOUT_S)
    assert "started" in out, out
    try:
        yield plc_m_generator
    finally:
        plc_m_generator.run("can_hal deinit")


@pytest.fixture
def bridge_can(plc, io_config, request: pytest.FixtureRequest) -> Iterator[None]:
    hw.bridge_start(plc, "can", "bridge", io_config, request, baud=BITRATE)
    yield
    hw.bridge_stop(plc, io_config, request)


@pytest.fixture
def plc_bus(bridge_can: None) -> Iterator["can.BusABC"]:
    b = can.Bus(interface="slcan", channel=hw.PORT, bitrate=BITRATE, sleep_after_open=0.2)
    try:
        hw.recv_frames(b, 2000, 0.2)  # flush anything already queued
        yield b
    finally:
        b.shutdown()


@pytest.fixture(scope="module")
def canbus_port(tb_client) -> str:
    path = hw.canbus_port(tb_client)
    if path is None:
        pytest.skip("bench [iface.canbus] adapter not present")
    return path


@pytest.fixture
def canbus_bus(canbus_port: str) -> Iterator["can.BusABC"]:
    b = can.Bus(interface="slcan", channel=canbus_port, bitrate=BITRATE, sleep_after_open=0.2)
    try:
        hw.recv_frames(b, 2000, 0.2)
        yield b
    finally:
        b.shutdown()


# ------------------------------------------------------------------ (a) bridge ceiling via the HAL generator


def test_hal_generator_saturates_bridge(plc, plc_bus: "can.BusABC", generator_can: GeneratorProc) -> None:
    """BMPLC_M floods the bus with 5000 back-to-back DLC=0 standard-ID frames at 1 Mbit (bounded
    per-frame retry -- see txflood's docstring -- not a single immediate attempt), BMPLC_XL's
    bridge receives them on its own CAN1 and forwards whatever it can over its own CDC port. This
    is the bridge's real ceiling, decoupled from any python-can/host-CDC pacing on the generation
    side and from the bench's CANable2 adapter entirely."""
    count = 5000
    can_id = 0x7A0

    before = _usb_state(plc)
    ok, failed, tx_ovfs, gen_elapsed_ms = _txflood(generator_can, count, can_id, timeout=30.0)
    got = hw.recv_frames(plc_bus, count, timeout=10.0 + count / 50)
    after = _usb_state(plc)

    gen_fps = ok / (gen_elapsed_ms / 1000.0) if gen_elapsed_ms else float("inf")
    bridge_fps = len(got) / (gen_elapsed_ms / 1000.0) if gen_elapsed_ms else float("inf")
    print(
        f"\n[HAL generator -> bridge @ {BITRATE} bps] generator put {ok}/{count} on the wire in "
        f"{gen_elapsed_ms}ms ({gen_fps:.0f} fps, failed={failed}, tx_ovfs={tx_ovfs}); "
        f"bridge forwarded {len(got)}/{ok} to host ({bridge_fps:.0f} fps of the generator's own rate)\n"
        f"[usb state delta] device_rx {after['device_rx'] - before['device_rx']}, "
        f"device_rx_drops {after['device_rx_drops'] - before['device_rx_drops']}, "
        f"usb_tx {after['usb_tx'] - before['usb_tx']}, usb_tx_drops {after['usb_tx_drops'] - before['usb_tx_drops']}"
    )

    assert ok > count * 0.9, f"generator itself failed to put most frames on the wire: ok={ok}/{count}"
    assert len(got) > 0, "bridge forwarded nothing to the host"
    # Generous floor matching the existing stress suite's own: catches a severe regression, not a
    # tight target -- see test_usb_bridge_can_bridge_stress.py's test_throughput_default_bitrate.
    assert bridge_fps > 12, f"bridge forwarding collapsed under HAL-generator load: {bridge_fps:.0f} fps"


def test_hal_generator_sustained_load(plc, plc_bus: "can.BusABC", generator_can: GeneratorProc) -> None:
    """Several rounds rather than one single burst, watching usb_state's own counters between
    rounds for a monotonic leak/degradation a short burst wouldn't reveal, then a plain
    single-frame sanity check that the bridge is still fully functional afterwards."""
    rounds = 5
    count_per_round = 1000
    can_id = 0x7B0

    delivered_per_round: list[int] = []
    for i in range(rounds):
        hw.recv_frames(plc_bus, 2000, 0.1)  # drain anything still arriving from the previous round
        ok, failed, tx_ovfs, elapsed_ms = _txflood(generator_can, count_per_round, can_id, timeout=15.0)
        got = hw.recv_frames(plc_bus, count_per_round, timeout=5.0 + count_per_round / 50)
        delivered_per_round.append(len(got))
        print(
            f"[sustained round {i}] generator ok={ok}/{count_per_round} failed={failed} in {elapsed_ms}ms, "
            f"bridge delivered {len(got)}/{count_per_round}"
        )
        time.sleep(0.2)

    print(f"[sustained load] delivered per round: {delivered_per_round}")
    assert all(d > 0 for d in delivered_per_round), "at least one round delivered nothing at all"

    # Still functional afterwards: a single, unhurried frame must round-trip cleanly.
    hw.recv_frames(plc_bus, 2000, 0.2)
    ok, failed, _, _ = _txflood(generator_can, 1, 0x7C0, timeout=5.0)
    assert ok == 1 and failed == 0, (ok, failed)
    [frame] = hw.recv_frames(plc_bus, 1, RX_TIMEOUT_S)
    assert frame.arbitration_id == 0x7C0


def test_concurrent_bidirectional_load(
    plc, plc_bus: "can.BusABC", canbus_bus: "can.BusABC", generator_can: GeneratorProc
) -> None:
    """Every test above loads one direction at a time. Real deployments see traffic both ways at
    once -- and usb->device is exactly the direction with usb_bridge_can.c's can_send_frame()
    busy-wait retry (measured harmless under host-only pacing alone, see TODO.md) -- under genuine
    bus contention, not just host-side pacing, is a different question: does the host's own
    usb->device send still succeed when BMPLC_M is simultaneously flooding the same physical bus?

    BMPLC_M repeats its device->host flood in the background (several rounds, long enough to
    overlap the host's necessarily much slower python-can loop) while the host concurrently sends
    its own frames at a LOWER arbitration ID (0x001, wins arbitration against the flood's 0x7F0 on
    every collision) through plc_bus -- CANable2 (`canbus_bus`) is the independent witness that
    those host frames actually reached the physical bus, not just that the device accepted them
    into a mailbox."""
    flood_rounds = 10
    flood_count = 3000
    flood_id = 0x7F0  # loses arbitration against the host's frames below on every collision
    host_count = 200
    host_id = 0x001  # lowest practical ID -- wins arbitration against flood_id every time

    hw.recv_frames(plc_bus, 3000, 0.2)
    hw.recv_frames(canbus_bus, 3000, 0.2)

    flood_result: dict = {}

    def _flood() -> None:
        rounds = [_txflood(generator_can, flood_count, flood_id, timeout=20.0) for _ in range(flood_rounds)]
        flood_result["ok"] = sum(r[0] for r in rounds)
        flood_result["failed"] = sum(r[1] for r in rounds)
        flood_result["elapsed_ms"] = sum(r[3] for r in rounds)

    before = _usb_state(plc)
    t = threading.Thread(target=_flood)
    t.start()

    # A bare send() loop clears host_count in milliseconds (confirmed on real hardware: 200 frames
    # in ~20ms) -- far shorter than the ~1.5s the background flood runs for, so the two would barely
    # overlap at all without pacing. A small per-frame sleep spreads the host side across roughly
    # the flood's own duration, so the two genuinely contend for the bus throughout, not just at t=0.
    host_pace_s = 0.008
    sent_host = [can.Message(arbitration_id=host_id, data=[i & 0xFF], is_extended_id=False) for i in range(host_count)]
    t_host0 = time.monotonic()
    for msg in sent_host:
        plc_bus.send(msg)
        time.sleep(host_pace_s)
    host_elapsed = time.monotonic() - t_host0

    t.join(timeout=flood_rounds * 20.0 + 5.0)
    assert "ok" in flood_result, "generator flood thread never completed"
    after = _usb_state(plc)

    got_device_to_host = hw.recv_frames(plc_bus, flood_result["ok"], timeout=5.0 + flood_result["ok"] / 20)
    got_host_to_device = hw.recv_frames(canbus_bus, host_count, timeout=5.0 + host_count / 5)

    device_to_host_fps = (
        len(got_device_to_host) / (flood_result["elapsed_ms"] / 1000.0) if flood_result["elapsed_ms"] else float("inf")
    )
    host_to_device_fps = len(got_host_to_device) / host_elapsed if host_elapsed else float("inf")
    print(
        f"\n[concurrent bidirectional] device->host: generator put {flood_result['ok']}/{flood_rounds * flood_count} "
        f"on the wire across {flood_rounds} rounds while host was sending "
        f"({len(got_device_to_host)} reached host, {device_to_host_fps:.0f} fps); "
        f"host->device: sent {host_count} from host in {host_elapsed:.3f}s while flood was running, "
        f"{len(got_host_to_device)}/{host_count} reached the bus (witnessed by CANable2, {host_to_device_fps:.0f} fps)\n"
        f"[usb state delta] device_rx {after['device_rx'] - before['device_rx']}, "
        f"device_rx_drops {after['device_rx_drops'] - before['device_rx_drops']}, "
        f"device_tx {after['device_tx'] - before['device_tx']}, "
        f"device_tx_errors {after['device_tx_errors'] - before['device_tx_errors']}, "
        f"usb_tx {after['usb_tx'] - before['usb_tx']}, usb_tx_drops {after['usb_tx_drops'] - before['usb_tx_drops']}"
    )

    assert flood_result["ok"] > flood_rounds * flood_count * 0.9, (
        f"generator failed to put most frames on the wire even under contention: "
        f"{flood_result['ok']}/{flood_rounds * flood_count}"
    )
    assert len(got_device_to_host) > 0, "bridge forwarded nothing device->host under concurrent load"
    assert len(got_host_to_device) == host_count, (
        f"host->device frames lost under concurrent bus contention: {len(got_host_to_device)}/{host_count}"
    )
    assert after["device_tx_errors"] == before["device_tx_errors"], (
        "host->device sends failed outright under contention (CAN_TX_RETRIES exhausted) -- "
        f"delta={after['device_tx_errors'] - before['device_tx_errors']}"
    )


FRAME_SHAPES = [
    pytest.param(0, False, False, id="std-dlc0-data"),  # the shape test_hal_generator_saturates_bridge already covers
    pytest.param(4, False, False, id="std-dlc4-data"),
    pytest.param(8, False, False, id="std-dlc8-data"),  # max payload -- longest SLCAN ASCII line per frame
    pytest.param(0, True, False, id="ext-dlc0-data"),  # 29-bit ID -- longest arbitration field, longest ASCII ID
    pytest.param(8, True, False, id="ext-dlc8-data"),  # worst case combined: max payload + extended ID
    pytest.param(0, False, True, id="std-dlc0-rtr"),  # remote frame -- different slcan.c/usb_bridge_can.c code path
    pytest.param(0, True, True, id="ext-dlc0-rtr"),
]


@pytest.mark.parametrize("dlc,ext,rtr", FRAME_SHAPES)
def test_hal_generator_frame_shape_matrix(
    plc, plc_bus: "can.BusABC", generator_can: GeneratorProc, dlc: int, ext: bool, rtr: bool
) -> None:
    """test_hal_generator_saturates_bridge only ever used the shortest possible frame (standard ID,
    DLC=0) -- the shape that maximizes FRAME RATE (most frames/s, since per-frame fixed overhead
    dominates) but not necessarily the shape that stresses every part of the bridge hardest: a full
    8-byte payload roughly doubles the SLCAN ASCII line length (more USB-CDC bytes/frame), an
    extended 29-bit ID lengthens both the wire arbitration field and the ASCII ID encoding, and RTR
    frames exercise `usb_bridge_can.c`'s separate 'r'/'R' formatting path entirely. This sweeps the
    combinations to see whether any of them -- not just the shortest-frame case -- reveals a real
    ceiling or loss the single-shape test couldn't."""
    count = 3000
    can_id = 0x1ABCDE0 if ext else 0x7E0

    before = _usb_state(plc)
    ok, failed, tx_ovfs, gen_elapsed_ms = _txflood(generator_can, count, can_id, timeout=30.0, ext=ext, rtr=rtr, dlc=dlc)
    got = hw.recv_frames(plc_bus, count, timeout=10.0 + count / 20)
    after = _usb_state(plc)

    theoretical_fps = 1_000_000 / _approx_frame_bits(ext, rtr, dlc)  # BITRATE is 1 Mbit -- see module constant
    gen_fps = ok / (gen_elapsed_ms / 1000.0) if gen_elapsed_ms else float("inf")
    bridge_fps = len(got) / (gen_elapsed_ms / 1000.0) if gen_elapsed_ms else float("inf")
    print(
        f"\n[frame shape dlc={dlc} ext={int(ext)} rtr={int(rtr)}] theoretical ceiling ~{theoretical_fps:.0f} fps; "
        f"generator put {ok}/{count} on the wire in {gen_elapsed_ms}ms ({gen_fps:.0f} fps, failed={failed}, "
        f"tx_ovfs={tx_ovfs}); bridge forwarded {len(got)}/{ok} to host ({bridge_fps:.0f} fps)\n"
        f"[usb state delta] device_rx {after['device_rx'] - before['device_rx']}, "
        f"device_rx_drops {after['device_rx_drops'] - before['device_rx_drops']}, "
        f"usb_tx {after['usb_tx'] - before['usb_tx']}, usb_tx_drops {after['usb_tx_drops'] - before['usb_tx_drops']}"
    )

    assert ok > count * 0.9, f"generator itself failed to put most frames on the wire: ok={ok}/{count}"
    assert len(got) > 0, "bridge forwarded nothing to the host for this frame shape"
    assert bridge_fps > 12, f"bridge forwarding collapsed for dlc={dlc} ext={ext} rtr={rtr}: {bridge_fps:.0f} fps"

    # Shape sanity on whatever arrived, not just counts -- catches a bridge that silently truncates
    # payload or mis-tags ext/rtr under load, not just one that drops frames outright.
    sample = got[len(got) // 2]
    assert sample.is_extended_id == ext, sample
    assert sample.is_remote_frame == rtr, sample
    assert sample.dlc == dlc, sample


# ------------------------------------------------------------------ (b) CANable2's own isolated ceiling


def test_canable_adapter_isolated_ceiling(generator_can: GeneratorProc, canbus_bus: "can.BusABC") -> None:
    """The same HAL generator, but BMPLC_XL's bridge is never started for this test -- the only
    measured hop is the bench's CANable 2.0 adapter's own CAN-to-USB-CDC forwarding (confirmed via
    its USB descriptor to be running github.com/normaldotcom/canable2.git). This is the number
    needed to know whether that adapter is itself a confound in every OTHER test in this suite that
    uses it as a second CAN node -- see this module's docstring."""
    count = 5000
    can_id = 0x7D0

    ok, failed, tx_ovfs, gen_elapsed_ms = _txflood(generator_can, count, can_id, timeout=30.0)
    got = hw.recv_frames(canbus_bus, count, timeout=10.0 + count / 50)

    fps = len(got) / (gen_elapsed_ms / 1000.0) if gen_elapsed_ms else float("inf")
    print(
        f"\n[HAL generator -> CANable2 isolated @ {BITRATE} bps] generator put {ok}/{count} on the wire in "
        f"{gen_elapsed_ms}ms (failed={failed}, tx_ovfs={tx_ovfs}); "
        f"CANable2 forwarded {len(got)}/{ok} to host ({fps:.0f} fps)"
    )

    assert ok > count * 0.9, f"generator itself failed to put most frames on the wire: ok={ok}/{count}"
    assert len(got) > 0, "CANable2 forwarded nothing to the host"
    assert fps > 12, f"CANable2's own forwarding collapsed under HAL-generator load: {fps:.0f} fps"


# ------------------------------------------------------------------ (c) DATA_OVERRUN latch regression


SLCAN_STATUS_DATA_OVERRUN = 1 << 3


def _drain_until_quiet(bus: "can.BusABC", max_s: float = 60.0, quiet_after_s: float = 1.0) -> int:
    """Keep calling bus.recv() until nothing new has arrived for `quiet_after_s`, capped at `max_s`
    total -- unlike a fixed count/timeout, this copes with an arbitrarily large backlog (e.g. tens
    of thousands of frames accumulated while a test intentionally never read plc_bus for a while).
    bus.recv() goes through slcanBus._recv_internal(), which checks its own `_queue` (populated by
    _read_slcan_status()'s requeuing of non-'F' lines) before reading fresh serial data, so this
    drains both -- plc_bus.flush() alone only resets the OS-level pyserial buffer, not that queue."""
    deadline = time.monotonic() + max_s
    last_data = time.monotonic()
    count = 0
    while time.monotonic() < deadline:
        msg = bus.recv(0.2)
        if msg is not None:
            count += 1
            last_data = time.monotonic()
        elif time.monotonic() - last_data > quiet_after_s:
            break
    return count


def _read_slcan_status(bus: "can.BusABC", timeout: float = 2.0) -> int:
    """Raw Lawicel 'F' status query, bypassing python-can's Message-oriented API entirely: `F`
    answers `Fxx\\r` (see usb_bridge_can.c's slcan_status()), and reading it clears status_flags on
    the device -- the exact behavior this regression test needs to drive directly, which
    python-can's slcan backend doesn't expose a public method for. Uses the same `_write`/`_read`/
    `_queue` internals `slcanBus.get_version()`/`get_serial_number()` already use for this exact
    kind of raw command/response exchange (there's no public API for it, but this is the sanctioned
    internal mechanism, not a reach into a private pyserial handle)."""
    deadline = time.monotonic() + timeout
    bus._write("F")  # noqa: SLF001
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        string = bus._read(remaining)  # noqa: SLF001
        if string is None:
            break
        if string and string[0] == "F":
            return int(string[1:3], 16)
        # Not our response (e.g. a leftover frame notification) -- requeue it so normal recv()
        # still sees it, exactly like get_version()/get_serial_number() do internally.
        bus._queue.put_nowait(string)  # noqa: SLF001
    raise AssertionError(f"no 'F' response within {timeout}s")


def test_data_overrun_flag_not_latched_forever(plc, plc_bus: "can.BusABC", generator_can: GeneratorProc) -> None:
    """Regression test for the device_rx_drops/SLCAN_STATUS_DATA_OVERRUN latch bug fixed in
    usb_bridge_can.c's can_on_events(): the original code raised DATA_OVERRUN on `device_rx_drops !=
    0`, a monotonic cumulative counter -- so once a single frame was ever dropped, the bit relatched
    on every subsequent RX event forever, even with no further drop. The fix compares against the
    drop count last seen, so the bit should appear exactly once per new drop and then clear.

    Inducing a REAL drop (confirmed architecturally, not just by inspection): usb_bridge_cdc_write()
    buffers into a 256-byte tx_buf and only flushes to the USB CDC FIFO when full or on structural
    boundaries; usb_bridge_cdc_flush() waits up to USB_BRIDGE_USB_TX_TIMEOUT_MS=100ms for TX-complete
    before giving up -- and that wait blocks the SAME bridge thread that drains the 32-deep
    CAN_RX_QUEUE_LEN rx_queue. So a CAN flood arriving while this test simply never calls
    plc_bus.recv() stalls the drain for up to 100ms at a time while the hardware RX ISR keeps
    putting frames in, overflowing the software queue -- a real, not synthetic, device_rx_drops."""
    hw.recv_frames(plc_bus, 5000, 0.3)  # drain anything left over from an earlier test
    status = _read_slcan_status(plc_bus)
    assert status & SLCAN_STATUS_DATA_OVERRUN == 0, f"overrun flag already set before inducing one: {status:#04x}"

    before = _usb_state(plc)
    # Deliberately NOT draining plc_bus across any of these rounds -- see docstring. A single
    # 10000-frame round (measured: ~60KB of SLCAN ASCII) was NOT enough to force a real stall on
    # this host/OS (its USB-CDC driver evidently keeps buffering well past what one flush's 256-byte
    # tx_buf + 100ms timeout would suggest, independent of whether the Python process calls recv()).
    # Repeat many rounds, accumulating well past a megabyte of unread backlog, to find the point
    # where that OS/driver-level slack genuinely runs out.
    total_ok = total_count = 0
    rounds = 0
    max_rounds = 40
    while rounds < max_rounds:
        ok, failed, tx_ovfs, elapsed_ms = _txflood(generator_can, 10000, 0x7E8, timeout=30.0)
        total_ok += ok
        total_count += 10000
        rounds += 1
        mid = _usb_state(plc)
        print(
            f"[overrun regression] round {rounds}: generator put {ok}/10000 on the wire in {elapsed_ms}ms, "
            f"cumulative {total_ok}/{total_count}; device_rx_drops delta so far="
            f"{mid['device_rx_drops'] - before['device_rx_drops']}, usb_tx_drops delta="
            f"{mid['usb_tx_drops'] - before['usb_tx_drops']}"
        )
        if mid["device_rx_drops"] > before["device_rx_drops"]:
            break
    after_flood = _usb_state(plc)
    print(
        f"\n[overrun regression] stopped after {rounds} round(s), {total_ok}/{total_count} total on the wire "
        f"without the host reading plc_bus; device_rx_drops delta={after_flood['device_rx_drops'] - before['device_rx_drops']}, "
        f"usb_tx_drops delta={after_flood['usb_tx_drops'] - before['usb_tx_drops']}"
    )
    assert after_flood["device_rx_drops"] > before["device_rx_drops"], (
        "failed to induce a real device_rx_drops overrun -- can't exercise the latch fix without one"
    )

    # Not hw.recv_frames here: ~180000 unread frames is enough to overrun the HOST's own OS-level
    # USB-CDC buffering too (confirmed on real hardware -- not just the device's 32-deep rx_queue),
    # and reading it back line-by-line through slcanBus's parser both takes a very long time and can
    # tear a line mid-frame (raising ValueError out of _recv_internal's hex parsing). `flush()` is
    # the right tool here: it calls pyserial's reset_input_buffer(), discarding the OS-level backlog
    # outright in one call instead of parsing through it. One settle pause + a second flush catches
    # whatever trickles in right after the first (the device's own tx_buf/CDC FIFO may still be
    # draining the last of its backlog for a moment after the flood stopped).
    plc_bus.flush()
    time.sleep(1.0)
    plc_bus.flush()

    status_after_drop = _read_slcan_status(plc_bus, timeout=5.0)
    assert status_after_drop & SLCAN_STATUS_DATA_OVERRUN, (
        f"DATA_OVERRUN not raised right after a real drop: {status_after_drop:#04x}"
    )

    # Reading F clears status_flags (Lawicel convention) -- a second read, with no NEW drop since,
    # must NOT show DATA_OVERRUN again. Before the fix this always reappeared (bare != 0 check).
    status_second_read = _read_slcan_status(plc_bus)
    assert status_second_read & SLCAN_STATUS_DATA_OVERRUN == 0, (
        f"DATA_OVERRUN re-latched on a read with no new drop since the last one: {status_second_read:#04x} "
        "-- the device_rx_drops != 0 bug is back"
    )

    # A third read, after one completely unrelated, successfully-delivered normal frame, must also
    # stay clear -- the bug specifically relatched on every subsequent RX event, not just on F reads.
    ok, failed, _, _ = _txflood(generator_can, 1, 0x7E9, timeout=5.0)
    assert ok == 1 and failed == 0, (ok, failed)
    hw.recv_frames(plc_bus, 1, RX_TIMEOUT_S)
    status_third_read = _read_slcan_status(plc_bus)
    assert status_third_read & SLCAN_STATUS_DATA_OVERRUN == 0, (
        f"DATA_OVERRUN reappeared after an unrelated normal RX event: {status_third_read:#04x}"
    )


# ------------------------------------------------------------------ (d) bus-error detection/reporting + recovery


SLCAN_STATUS_BUS_ERROR = 1 << 7
BUSOFF_DUPLICATE_ID = 0x100  # same id/mechanism as can_hal_test.py's own bus-off test, see below


def test_bus_error_reported_and_recovers_via_slcan(
    plc, plc_bus: "can.BusABC", generator_can: GeneratorProc
) -> None:
    """Neither SLCAN F's BUS_ERROR bit (bit 7) nor post-error recovery has any existing coverage
    through the bridge: user_tests/can_hal_test/testbench/test_can_hal.py's
    test_bus_off_via_duplicate_id already proves this exact duplicate-ID-collision mechanism drives
    a genuine bus-off, but it exercises rhs_hal_can DIRECTLY via the `can_hal` RTT CLI, never through
    usb_bridge/SLCAN at all (test_status_no_bus_errors in test_usb_bridge_can_app.py only checks `F`
    reports *no* errors in App mode, where no physical CAN ever starts).

    Mechanism (mirrors _DuplicateIdSender's reasoning there): a lone error-passive transmitter whose
    only fault is an ACK error, seeing no dominant bit while it sends its own passive error flag, is
    specifically exempted from TEC incrementing further by the CAN fault-confinement spec -- so
    BMPLC_M flooding an empty (DLC=0) frame at BUSOFF_DUPLICATE_ID alone would never drive a real
    error. Racing a DLC=8 frame at the SAME id from the host (through plc_bus -- the bridge's own
    can_send_frame()) makes the very first DLC bit diverge whenever both sides start at once: a
    genuine bit error for the bridge specifically, not a synthetic one."""
    hw.recv_frames(plc_bus, 2000, 0.2)
    _read_slcan_status(plc_bus)  # discard: a freshly-opened channel can see a one-off startup SCE
    # transient (e.g. the bus settling as other nodes come up) before anything in this test runs --
    # clear it once so the precondition below reflects steady state, not boot noise.
    status = _read_slcan_status(plc_bus)
    assert status & SLCAN_STATUS_BUS_ERROR == 0, f"bus-error flag already set before inducing one: {status:#04x}"

    flood_stop = threading.Event()
    flood_result: dict = {"ok": 0, "failed": 0}

    def _flood_continuously() -> None:
        while not flood_stop.is_set():
            ok, failed, _, _ = _txflood(generator_can, 2000, BUSOFF_DUPLICATE_ID, timeout=10.0)
            flood_result["ok"] += ok
            flood_result["failed"] += failed

    t = threading.Thread(target=_flood_continuously)
    t.start()

    before = _usb_state(plc)
    deadline = time.monotonic() + 20.0
    errors_seen = 0
    collider_msg = can.Message(arbitration_id=BUSOFF_DUPLICATE_ID, data=[0] * 8, is_extended_id=False)
    while time.monotonic() < deadline:
        try:
            plc_bus.send(collider_msg)
        except can.CanError:
            pass  # expected once the bridge's own TX starts failing under a real error condition
        mid = _usb_state(plc)
        errors_seen = mid["device_errors"] - before["device_errors"]
        if errors_seen > 0:
            break

    flood_stop.set()
    t.join(timeout=15.0)
    print(
        f"\n[bus error via SLCAN] device_errors delta={errors_seen}; collider (BMPLC_M) "
        f"ok={flood_result['ok']} failed={flood_result['failed']} during the window"
    )
    assert errors_seen > 0, "no SCE/error event ever registered through the bridge during the collision window"

    status_during_error = _read_slcan_status(plc_bus)
    assert status_during_error & SLCAN_STATUS_BUS_ERROR, (
        f"BUS_ERROR not reported via SLCAN F despite a real error event: {status_during_error:#04x}"
    )

    # Recovery: bxCAN's ABOM clears bus-off automatically once the bus is idle (same conclusion
    # test_bus_off_via_duplicate_id's own docstring draws) -- give it a moment with the collider
    # stopped, then prove the bridge still forwards a completely unrelated, normal frame afterward.
    # plc_bus.flush() alone isn't enough here: slcanBus._recv_internal() checks its own `_queue`
    # (a plain Python SimpleQueue) BEFORE reading fresh serial data, and _read_slcan_status() above
    # pushed every non-"F" line it saw into that same queue while draining past the collision's own
    # 0x100 traffic -- flush() resets pyserial's OS-level buffer, not this separate in-process queue.
    # Drain both out, then look specifically for the recovery frame's id among whatever else trickles
    # in, rather than assuming the very next frame received is necessarily it.
    time.sleep(1.0)
    plc_bus.flush()
    drained = _drain_until_quiet(plc_bus)
    print(f"[bus error via SLCAN] drained {drained} backlogged frame(s) before checking recovery")
    ok, failed, _, _ = _txflood(generator_can, 1, 0x7F5, timeout=5.0)
    assert ok == 1 and failed == 0, (ok, failed)
    got = hw.recv_frames(plc_bus, 20, RX_TIMEOUT_S)
    assert any(f.arbitration_id == 0x7F5 for f in got), (
        f"bridge did not resume forwarding normal frames after the error -- got {[hex(f.arbitration_id) for f in got]}"
    )
