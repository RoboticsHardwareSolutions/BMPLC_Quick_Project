"""HIL test of rhs_hal_serial (RS232/RS485/RS422) through the `serial_hal` RTT CLI command
(user_tests/serial_hal_test/target/serial_hal_test.c) -- the HAL layer directly, not
usb_bridge_serial.c. The bench's [iface.rs232]/[iface.rs485]/[iface.rs422] adapters
(testbench/testbench.toml) each play the role of a second node wired to the DUT's physical
bus -- one PLC at a time, same as can_hal_test's [iface.canbus].

    PLC_TYPE=BMPLC_M PLC_BIN=build/bmplc_m-serial/bmplc.bin uv run pytest \
        user_tests/serial_hal_test/testbench/ -v

A plain `pytest` run with no PLC_TYPE/JLINK_SERIAL set just skips (conftest's hil_available());
with hardware but no bench adapter detected for a given channel, that channel's tests skip.
"""

from __future__ import annotations

import os
import re
import time
import zlib
from typing import Iterator

import pytest
import serial as pyserial

import testbench_client  # name kept off the module namespace, same reasoning as test_can_hal.py
from conftest import hil_available

pytestmark = [
    pytest.mark.skipif(
        not hil_available(),
        reason="serial_hal tests need RTT: set PLC_TYPE (HIL stand) or JLINK_SERIAL and MCU",
    ),
    pytest.mark.profile_serial,
]

BAUD = 115200
RX_TIMEOUT_S = 1.0
RX_POLL_INTERVAL_S = 0.05

_IFACE_BY_CHANNEL = {
    "rs232": testbench_client.TB_IFACE_RS232,
    "rs485": testbench_client.TB_IFACE_RS485,
    "rs422": testbench_client.TB_IFACE_RS422,
}


_UNSUPPORTED_CHANNELS_BY_PLC = {
    "BMPLC_XL": ("rs422",),
}


def _skip_if_channel_unsupported(channel: str) -> None:
    # RS422 doesn't exist on BMPLC_XL at all -- rhs_hal_serial_init() rhs_crash()es on it
    # there instead of the CLI rejecting the word "rs422" at parse time (see
    # rhs_hal_serial.h's RHSHalSerialId doc comment). Any test that reaches
    # rhs_hal_serial_init() with a real baud must skip explicitly instead of hitting that
    # crash and failing on the wrong assertion.
    plc_type = os.environ.get("PLC_TYPE")
    if channel in _UNSUPPORTED_CHANNELS_BY_PLC.get(plc_type, ()):
        pytest.skip(f"{channel} does not exist on {plc_type}")


def _iface_port(tb_client: "testbench_client.TestbenchClient", channel: str) -> str:
    present, path = tb_client.iface_available(_IFACE_BY_CHANNEL[channel])
    if not present:
        pytest.skip(f"bench [iface.{channel}] adapter not present")
    return path


@pytest.fixture(scope="module")
def rs232_port(tb_client: "testbench_client.TestbenchClient") -> str:
    return _iface_port(tb_client, "rs232")


@pytest.fixture
def rs232_serial(rs232_port: str) -> Iterator[pyserial.Serial]:
    ser = pyserial.Serial(rs232_port, BAUD, timeout=0.1)
    try:
        yield ser
    finally:
        ser.close()


@pytest.fixture(scope="module")
def rs485_port(tb_client: "testbench_client.TestbenchClient") -> str:
    return _iface_port(tb_client, "rs485")


@pytest.fixture
def rs485_serial(rs485_port: str) -> Iterator[pyserial.Serial]:
    ser = pyserial.Serial(rs485_port, BAUD, timeout=0.1)
    try:
        yield ser
    finally:
        ser.close()


@pytest.fixture(scope="module")
def rs422_port(tb_client: "testbench_client.TestbenchClient") -> str:
    # The bench's [iface.rs422] USB adapter being physically present says nothing about
    # whether the firmware itself supports the channel -- see _skip_if_channel_unsupported.
    _skip_if_channel_unsupported("rs422")
    return _iface_port(tb_client, "rs422")


@pytest.fixture
def rs422_serial(rs422_port: str) -> Iterator[pyserial.Serial]:
    ser = pyserial.Serial(rs422_port, BAUD, timeout=0.1)
    try:
        yield ser
    finally:
        ser.close()


# Real DMA request mapping (see rhs_hal_serial.c's platform defines block): RS485 has no
# DMA at all on BMPLC_M (UART5 isn't in STM32F103's DMA1/DMA2 request tables, RM0008) --
# calling any serial_hal dma_* command for it crashes the whole board (rhs_crash), not just
# fails the one assertion. RS422 doesn't exist on BMPLC_XL. Skip rather than parametrize
# broadly: getting this wrong takes the shared bench down for every other test too.
_DMA_CHANNELS_BY_PLC = {
    "BMPLC_M": ("rs232", "rs422"),
    "BMPLC_XL": ("rs232", "rs485"),
}


def _skip_if_channel_has_no_dma(channel: str) -> None:
    plc_type = os.environ.get("PLC_TYPE")
    allowed = _DMA_CHANNELS_BY_PLC.get(plc_type, ())
    if channel not in allowed:
        pytest.skip(f"{channel} has no DMA support on {plc_type or '(desk board)'}")


def _init_channel(plc, channel: str) -> None:
    out = plc.run(f"serial_hal init {channel} {BAUD}")
    assert "started" in out, f"serial_hal init {channel} failed: {out!r}"


def _poll_rx_hex(plc, channel: str, expected_hex: str, timeout: float = RX_TIMEOUT_S) -> str:
    """Poll `serial_hal rx <channel>` until `expected_hex` shows up in the accumulated hex
    dump or `timeout` elapses -- same reasoning as test_can_hal.py's _poll_rx: the RTT round
    trip is slower than the bus, so a single poll right after the bench writes can race the
    byte-rx ISR."""
    deadline = time.monotonic() + timeout
    last = ""
    while time.monotonic() < deadline:
        out = plc.run(f"serial_hal rx {channel}")
        m = re.search(r"data=([0-9a-f]*)", out)
        last = m.group(1) if m else out
        if m and expected_hex in m.group(1):
            return last
        time.sleep(RX_POLL_INTERVAL_S)
    return last


@pytest.mark.parametrize("channel", ["rs232", "rs485", "rs422"])
def test_device_tx_reaches_bench_adapter(plc, channel: str, request: pytest.FixtureRequest) -> None:
    bench_serial: pyserial.Serial = request.getfixturevalue(f"{channel}_serial")
    _init_channel(plc, channel)
    # A freshly-enabled UART can put a single stray byte on the line right around
    # HAL_UART_Init() (confirmed on hardware: a sub-bit-width edge glitch, not a real data
    # byte) -- harmless to real traffic since nothing downstream treats "channel just
    # enabled" as a moment data must already be flowing, but it would otherwise shift this
    # test's fixed-size read() by one byte. Flush it before asserting on content sent after.
    bench_serial.reset_input_buffer()

    out = plc.run(f"serial_hal tx {channel} 48656c6c6f")  # "Hello"
    assert "tx sent" in out, f"serial_hal tx {channel} failed: {out!r}"

    data = bench_serial.read(5)
    assert data == b"Hello", f"bench [iface.{channel}] adapter received {data!r}, expected b'Hello'"


@pytest.mark.parametrize("channel", ["rs232", "rs485", "rs422"])
def test_bench_adapter_reaches_device(plc, channel: str, request: pytest.FixtureRequest) -> None:
    bench_serial: pyserial.Serial = request.getfixturevalue(f"{channel}_serial")
    _init_channel(plc, channel)

    bench_serial.write(b"Hi!!")
    bench_serial.flush()

    hexdump = _poll_rx_hex(plc, channel, "48692121")  # "Hi!!"
    assert "48692121" in hexdump, f"serial_hal rx {channel} never saw b'Hi!!', last dump: {hexdump!r}"


# Every other test in this module inits at the one fixed BAUD (115200) -- the init() baud
# argument itself has no dedicated coverage across the range rhs_hal_serial is actually used
# at in practice. ST's HAL_UART_Init() silently accepts any baud without validating
# achievability (see the removed test_init_fails_cleanly_on_unachievable_baud comment below),
# so "started" alone proves nothing about a given rate -- only a real round-trip does.
BAUD_RATES_TO_TEST = [9600, 38400, 115200, 230400]


@pytest.mark.parametrize("baud", BAUD_RATES_TO_TEST)
@pytest.mark.parametrize("channel", ["rs232", "rs485", "rs422"])
def test_tx_rx_roundtrip_at_various_baud_rates(
    plc, channel: str, baud: int, request: pytest.FixtureRequest
) -> None:
    bench_serial: pyserial.Serial = request.getfixturevalue(f"{channel}_serial")
    bench_serial.baudrate = baud
    out = plc.run(f"serial_hal init {channel} {baud}")
    assert "started" in out, f"serial_hal init {channel} {baud} failed: {out!r}"
    bench_serial.reset_input_buffer()  # same stray-byte-at-enable reasoning as test_device_tx_reaches_bench_adapter

    out = plc.run(f"serial_hal tx {channel} 48656c6c6f")  # "Hello"
    assert "tx sent" in out, f"serial_hal tx {channel} failed at {baud} baud: {out!r}"
    data = bench_serial.read(5)
    assert data == b"Hello", f"bench [iface.{channel}] adapter received {data!r} at {baud} baud, expected b'Hello'"

    bench_serial.write(b"Hi!!")
    bench_serial.flush()
    hexdump = _poll_rx_hex(plc, channel, "48692121")
    assert "48692121" in hexdump, f"serial_hal rx {channel} never saw b'Hi!!' at {baud} baud, last dump: {hexdump!r}"


@pytest.mark.parametrize("channel", ["rs232", "rs485", "rs422"])
def test_baud_rate_switch_mid_session(plc, channel: str, request: pytest.FixtureRequest) -> None:
    """test_tx_rx_roundtrip_at_various_baud_rates proves each rate works in isolation, but each
    parametrized case gets a fresh bench_serial fixture (closed/reopened between cases) -- it
    never proves that RE-configuring an already-running channel to a DIFFERENT baud (cmd_init's
    own deinit-if-running-then-reinit path, exercised live rather than via a fresh test/fixture
    setup) hands back a channel that actually works at the new rate. Real consumers (e.g. a
    Modbus master changing baud at runtime) do exactly this: same bench connection throughout,
    speed changed several times in the middle of an ongoing session."""
    bench_serial: pyserial.Serial = request.getfixturevalue(f"{channel}_serial")
    for baud in BAUD_RATES_TO_TEST:
        bench_serial.baudrate = baud
        out = plc.run(f"serial_hal init {channel} {baud}")
        assert "started" in out, f"serial_hal init {channel} {baud} failed mid-session: {out!r}"
        bench_serial.reset_input_buffer()

        out = plc.run(f"serial_hal tx {channel} 48656c6c6f")  # "Hello"
        assert "tx sent" in out, f"serial_hal tx {channel} failed at {baud} baud mid-session: {out!r}"
        data = bench_serial.read(5)
        assert data == b"Hello", (
            f"bench [iface.{channel}] adapter received {data!r} at {baud} baud right after a live "
            f"speed switch, expected b'Hello'"
        )

        bench_serial.write(b"Hi!!")
        bench_serial.flush()
        hexdump = _poll_rx_hex(plc, channel, "48692121")
        assert "48692121" in hexdump, (
            f"serial_hal rx {channel} never saw b'Hi!!' at {baud} baud right after a live speed "
            f"switch, last dump: {hexdump!r}"
        )


def _poll_dma_rx_hex(plc, channel: str, expected_hex: str, timeout: float = RX_TIMEOUT_S) -> str:
    """Same polling idea as _poll_rx_hex, but against `serial_hal dma_rx` (rhs_hal_serial_dma_rx(),
    the pull-style DMA RX API) instead of the byte-mode `serial_hal rx`."""
    deadline = time.monotonic() + timeout
    last = ""
    while time.monotonic() < deadline:
        out = plc.run(f"serial_hal dma_rx {channel}")
        m = re.search(r"data=([0-9a-f]*)", out)
        last = m.group(1) if m else out
        if m and expected_hex in m.group(1):
            return last
        time.sleep(RX_POLL_INTERVAL_S)
    return last


@pytest.mark.parametrize("channel", ["rs232", "rs485", "rs422"])
def test_device_dma_tx_reaches_bench_adapter(plc, channel: str, request: pytest.FixtureRequest) -> None:
    _skip_if_channel_has_no_dma(channel)
    bench_serial: pyserial.Serial = request.getfixturevalue(f"{channel}_serial")
    _init_channel(plc, channel)
    bench_serial.reset_input_buffer()  # same stray-byte-at-enable reasoning as the blocking tx test

    out = plc.run(f"serial_hal dma_tx {channel} 444d4121")  # "DMA!"
    assert "dma tx done" in out, f"serial_hal dma_tx {channel} failed: {out!r}"

    data = bench_serial.read(4)
    assert data == b"DMA!", f"bench [iface.{channel}] adapter received {data!r}, expected b'DMA!'"


@pytest.mark.parametrize("channel", ["rs232", "rs485", "rs422"])
def test_dma_tx_sustained_many_rounds(plc, channel: str, request: pytest.FixtureRequest) -> None:
    """test_device_dma_tx_reaches_bench_adapter only ever sends one 4-byte DMA TX. `dma_tx`'s
    hex argument is nominally capped at 255 bytes (serial_hal_test.c's cmd_dma_tx), but the
    CLI's own input line buffer (cli.c's MAX_LINE_LENGTH, 64 bytes total including the command
    and channel name) is the real, much tighter limit in practice -- confirmed on hardware: a
    longer line is silently truncated before cmd_dma_tx ever sees it, not rejected cleanly.
    round_len is sized to stay well under that. This proves DMA TX holds up across many
    consecutive transfers on the SAME already-configured channel (dma_tx_configured is cached
    after round 0, exactly like a real sender would configure DMA once and just restart it per
    message), with content that changes every round so a corrupted/duplicated/dropped round
    shows up as a content mismatch at a specific round, not just a final byte-count mismatch."""
    _skip_if_channel_has_no_dma(channel)
    bench_serial: pyserial.Serial = request.getfixturevalue(f"{channel}_serial")
    _init_channel(plc, channel)
    bench_serial.reset_input_buffer()

    rounds = 100
    round_len = 16
    t0 = time.monotonic()
    for r in range(rounds):
        payload = bytes((r * 37 + i) & 0xFF for i in range(round_len))
        out = plc.run(f"serial_hal dma_tx {channel} {payload.hex()}")
        assert "dma tx done" in out, f"serial_hal dma_tx {channel} round {r} failed: {out!r}"
        data = bench_serial.read(round_len)
        assert data == payload, f"bench [iface.{channel}] adapter round {r} got {data!r}, expected {payload!r}"
    elapsed = time.monotonic() - t0
    total = rounds * round_len
    print(f"\n[DMA TX sustained {channel}] {rounds} rounds x {round_len} bytes = {total} bytes in {elapsed:.3f}s ({total / elapsed:.0f} B/s)")


@pytest.mark.parametrize("channel", ["rs232", "rs485", "rs422"])
def test_bench_adapter_reaches_device_dma(plc, channel: str, request: pytest.FixtureRequest) -> None:
    _skip_if_channel_has_no_dma(channel)
    bench_serial: pyserial.Serial = request.getfixturevalue(f"{channel}_serial")
    _init_channel(plc, channel)

    out = plc.run(f"serial_hal dma_rx_start {channel}")
    assert "dma rx started" in out, f"serial_hal dma_rx_start {channel} failed: {out!r}"

    bench_serial.write(b"Rx!!")
    bench_serial.flush()

    hexdump = _poll_dma_rx_hex(plc, channel, "52782121")  # "Rx!!"
    assert "52782121" in hexdump, f"serial_hal dma_rx {channel} never saw b'Rx!!', last dump: {hexdump!r}"


# Must match SERIAL_HAL_TEST_DMA_RX_BUFFER_SIZE in serial_hal_test.c -- the ring buffer whose
# wraparound this test specifically exercises.
_DMA_RX_RING_BUFFER_SIZE = 256


def _stat(plc, channel: str, timeout: float = 5.0) -> dict[str, int]:
    """run_until(expect="END"), not plain run(), and the capture anchored to that same "END"
    (findall()[-1], not search()) -- same reasoning as _dma_rx_crc's docstring, and the same
    fix needed here for a DIFFERENT root cause: rhs_hal_serial's own RX ISR RHS_LOG_E()s on
    FrameError/NoiseError/OverrunError asynchronously (e.g. right after a deliberate
    send_break() elsewhere in this module), and confirmed on hardware that one of those lines
    can land in the RTT buffer right as a plain run()'s "quiet period means done" heuristic is
    watching, satisfying it before cmd_stat()'s real "idle=..." line has even been printed --
    left unhandled, the real response then sits unread and desyncs every FOLLOWING command's
    response by one for the rest of the pytest session, not just this call. run_until() reads
    straight through a stray log line instead of stopping on it (it doesn't contain "END"),
    and the anchored capture takes the LAST idle=...END block in case more than one is present
    in the accumulated text."""
    out  = plc.run_until(f"serial_hal stat {channel}", expect="END", timeout=timeout)
    hits = re.findall(r"idle=(\d+) overrun=(\d+) noise=(\d+) frame_err=(\d+) rx_drops=(\d+)\r\nEND", out)
    assert hits, f"unexpected 'serial_hal stat {channel}' output: {out!r}"
    keys = ("idle", "overrun", "noise", "frame_err", "rx_drops")
    return dict(zip(keys, (int(g) for g in hits[-1])))


def _dma_rx_crc(plc, channel: str) -> tuple[int, int]:
    """(crc, count) from `serial_hal dma_rx_crc` -- see that command's own comment in
    serial_hal_test.c for why large-volume DMA RX tests verify via a running CRC32 instead of
    transferring every byte as hex over RTT: a multi-KB hex dump is slow enough to drain that
    it stressed the RTT read loop itself rather than the UART, and (confirmed on hardware) an
    unanchored hex-dump regex could latch onto a stale leftover response from an earlier poll
    sitting ahead of the fresh one in the RTT buffer -- silently comparing against the wrong
    bytes. A short, fixed-size "crc=.. count=.." response has neither problem regardless of
    how much data it represents."""
    out = plc.run(f"serial_hal dma_rx_crc {channel}")
    m = re.search(r"crc=([0-9a-f]+) count=(\d+)", out)
    assert m, f"unexpected 'serial_hal dma_rx_crc {channel}' output: {out!r}"
    return int(m.group(1), 16), int(m.group(2))


def _poll_dma_rx_crc(plc, channel: str, expected_count: int, timeout: float) -> tuple[int, int]:
    """Repeatedly folds newly-available DMA RX bytes into the device's running CRC32 (each
    poll only ever advances the running crc/count, never resets them -- see dma_rx_start's own
    reset) until `expected_count` bytes have been seen or `timeout` elapses. Returns the last
    (crc, count) observed."""
    deadline = time.monotonic() + timeout
    crc, count = 0, 0
    while time.monotonic() < deadline and count < expected_count:
        crc, count = _dma_rx_crc(plc, channel)
        if count < expected_count:
            time.sleep(RX_POLL_INTERVAL_S)
    return crc, count


@pytest.mark.parametrize("channel", ["rs232", "rs485", "rs422"])
def test_dma_rx_survives_multiple_ring_buffer_wraps(
    plc, channel: str, request: pytest.FixtureRequest
) -> None:
    """test_bench_adapter_reaches_device_dma only ever sends a single 4-byte burst -- nowhere
    near _DMA_RX_RING_BUFFER_SIZE. This is the direct regression test for bug #2 (the old
    design's buffer_rx_index_read never advanced, so RX DMA silently stalled/duplicated past
    the first lap of the ring): send several times the ring's capacity, as several separate
    bursts with a short gap between them (so the line goes idle and the IDLE-interrupt path --
    not just DMA's own TC/HT -- gets exercised repeatedly too, like real bursty traffic), and
    verify every byte arrives exactly once, in order, across at least two full wraps -- checked
    via a running CRC32 (`dma_rx_crc`), not a byte-for-byte hex dump; see _dma_rx_crc's
    docstring for why."""
    _skip_if_channel_has_no_dma(channel)
    bench_serial: pyserial.Serial = request.getfixturevalue(f"{channel}_serial")
    _init_channel(plc, channel)

    out = plc.run(f"serial_hal dma_rx_start {channel}")
    assert "dma rx started" in out, f"serial_hal dma_rx_start {channel} failed: {out!r}"

    payload = bytes(i & 0xFF for i in range(_DMA_RX_RING_BUFFER_SIZE * 3))  # > 2 full wraps
    chunk = 40
    for i in range(0, len(payload), chunk):
        bench_serial.write(payload[i : i + chunk])
        bench_serial.flush()
        time.sleep(0.02)  # let the line go idle between bursts -- see docstring

    crc, count = _poll_dma_rx_crc(plc, channel, len(payload), timeout=10.0)
    assert count == len(payload), (
        f"dma_rx_crc {channel} only saw {count} of {len(payload)} bytes sent across ring-buffer wraps"
    )
    assert crc == zlib.crc32(payload), f"dma_rx_crc {channel} mismatch after ring-buffer wraps: {crc:08x}"


@pytest.mark.parametrize("channel", ["rs232", "rs485", "rs422"])
def test_dma_sustained_large_volume_transfer(plc, channel: str, request: pytest.FixtureRequest) -> None:
    """test_dma_rx_survives_multiple_ring_buffer_wraps proves correctness across a few wraps of
    the ring; this proves it holds up over a much larger, continuous volume (tens of ring-buffer
    lengths) and reports real throughput, the same spirit as
    test_usb_bridge_can_bridge_hal_load.py's sustained-load tests for usb_bridge's CAN Bridge
    mode. Also checks serial_hal_test.c's own overrun/noise/frame-error counters (`stat`) stay
    at zero across the whole transfer -- a silent overrun mid-stream would otherwise show up
    only as a CRC mismatch, with no indication of why. Verified via a running CRC32
    (`dma_rx_crc`), not a byte-for-byte hex dump -- see _dma_rx_crc's docstring for why that
    matters even more here than in the wraps test above.

    Polls `dma_rx_crc` once per write chunk, interleaved with the writes, not only after the
    whole burst finishes: _DMA_RX_RING_BUFFER_SIZE (256 bytes) is tiny next to this payload
    (32 ring-lengths), and confirmed on hardware that a consumer who only reads AFTER a burst
    this much bigger than the ring has already finished writing cannot keep up -- the DMA
    (correctly, by design) keeps overwriting the ring with newer bytes the whole time nothing
    is draining it, so by the time a post-hoc read finally happens, everything older than the
    last `capacity` bytes is already gone. That's not a bug in rhs_hal_serial being tested
    here, it's the documented contract of a ring this size against a real producer rate --
    this test's own job is to prove correctness under *realistic* pull-API usage (drain
    roughly as data arrives), not to falsely blame the HAL for a test that never drained at
    all until after it was already too late to."""
    _skip_if_channel_has_no_dma(channel)
    bench_serial: pyserial.Serial = request.getfixturevalue(f"{channel}_serial")
    _init_channel(plc, channel)

    before = _stat(plc, channel)
    out = plc.run(f"serial_hal dma_rx_start {channel}")
    assert "dma rx started" in out, f"serial_hal dma_rx_start {channel} failed: {out!r}"

    payload_len = _DMA_RX_RING_BUFFER_SIZE * 32  # 8192 bytes -- a real volume, not a toy burst
    payload = bytes((i * 7 + i // 251) & 0xFF for i in range(payload_len))  # not a simple ramp
    write_chunk = 200  # near pyserial's own internal write granularity, minimal inter-chunk gap

    t0 = time.monotonic()
    crc, count = 0, 0
    for i in range(0, len(payload), write_chunk):
        bench_serial.write(payload[i : i + write_chunk])
        bench_serial.flush()
        crc, count = _dma_rx_crc(plc, channel)  # drain roughly as data arrives -- see docstring
    write_elapsed = time.monotonic() - t0

    if count < len(payload):
        crc, count = _poll_dma_rx_crc(plc, channel, len(payload), timeout=10.0)
    total_elapsed = time.monotonic() - t0

    after = _stat(plc, channel)
    throughput_bps = count / total_elapsed if total_elapsed else float("inf")
    print(
        f"\n[DMA sustained volume {channel}] sent {len(payload)} bytes to the bench adapter in "
        f"{write_elapsed:.3f}s; device collected {count} bytes in {total_elapsed:.3f}s "
        f"total ({throughput_bps:.0f} B/s); stat delta: overrun={after['overrun'] - before['overrun']} "
        f"noise={after['noise'] - before['noise']} frame_err={after['frame_err'] - before['frame_err']}"
    )

    assert after["overrun"] == before["overrun"], (
        f"overrun events during a sustained {len(payload)}-byte transfer on {channel}: "
        f"{after['overrun'] - before['overrun']}"
    )
    assert after["noise"] == before["noise"] and after["frame_err"] == before["frame_err"], (
        f"line errors during a sustained {len(payload)}-byte transfer on {channel}: "
        f"noise delta={after['noise'] - before['noise']}, frame_err delta={after['frame_err'] - before['frame_err']}"
    )
    assert count == len(payload), f"dma_rx_crc {channel} only saw {count} of {len(payload)} bytes"
    assert crc == zlib.crc32(payload), f"dma_rx_crc {channel} mismatch over {len(payload)} sustained bytes: {crc:08x}"


@pytest.mark.parametrize("channel", ["rs232", "rs485", "rs422"])
def test_configure_framing_7e1(plc, channel: str, request: pytest.FixtureRequest) -> None:
    """Non-default framing (7 data bits, even parity, 1 stop bit) -- regression coverage for
    rhs_hal_serial_configure_framing(), which previously didn't exist (init() hardcoded 8N1)."""
    bench_serial: pyserial.Serial = request.getfixturevalue(f"{channel}_serial")
    _init_channel(plc, channel)

    out = plc.run(f"serial_hal framing {channel} 7 E 1")
    assert "framing set" in out, f"serial_hal framing {channel} failed: {out!r}"

    bench_serial.bytesize = pyserial.SEVENBITS
    bench_serial.parity = pyserial.PARITY_EVEN
    bench_serial.stopbits = pyserial.STOPBITS_ONE
    bench_serial.reset_input_buffer()

    # Plain ASCII: every byte is < 0x80, so it round-trips unchanged under 7E1 framing --
    # the parity bit is handled by the hardware, not part of the payload.
    out = plc.run(f"serial_hal tx {channel} 4869")  # "Hi"
    assert "tx sent" in out, f"serial_hal tx {channel} failed: {out!r}"

    data = bench_serial.read(2)
    assert data == b"Hi", f"bench [iface.{channel}] adapter received {data!r} under 7E1 framing, expected b'Hi'"


@pytest.mark.parametrize("channel", ["rs232", "rs485", "rs422"])
def test_rx_events_idle_and_frame_error_are_counted(
    plc, channel: str, request: pytest.FixtureRequest
) -> None:
    """Of RHSHalSerialRxEvent's five bits, Idle and FrameError are the two this bench can
    trigger deterministically: a break condition (pyserial's send_break()) reliably produces a
    framing error on the receiving UART -- a break holds the line low past where a valid stop
    bit must sample high, which is exactly what FE detects (confirmed on hardware: not a
    synthetic/assumed trigger).

    IDLE specifically needs DMA RX mode, not byte mode: rhs_hal_serial_async_rx_start() only
    enables RXNE, while LL_USART_EnableIT_IDLE() is only ever called from
    *_async_rx_dma_configure() (see rhs_hal_serial.c) -- confirmed on hardware (this test
    originally tried byte mode first and the idle counter never moved at all). Every other DMA
    test in this module already relies on IDLE firing promptly to see short bursts, but nothing
    before this asserted on the counter itself.

    NoiseError and OverrunError have no deterministic trigger available from this bench, for
    the same reason test_init_fails_cleanly_on_unachievable_baud (see its removal comment
    below) isn't HIL-testable either: NoiseError needs genuine electrical noise or a baud
    mismatch subtle enough to misalign oversampling without also raising FE, neither
    reproducible on demand over clean bench wiring; OverrunError (hardware RDR overrun) needs
    the ISR to fail to keep up with RXNE, and at every baud this bench can drive, the ISR's RDR
    read happens orders of magnitude faster than the next byte can physically arrive -- nothing
    reachable from software here can force it."""
    _skip_if_channel_has_no_dma(channel)
    bench_serial: pyserial.Serial = request.getfixturevalue(f"{channel}_serial")
    _init_channel(plc, channel)
    out = plc.run(f"serial_hal dma_rx_start {channel}")
    assert "dma rx started" in out, f"serial_hal dma_rx_start {channel} failed: {out!r}"

    before = _stat(plc, channel)
    bench_serial.write(b"Hi")
    bench_serial.flush()
    time.sleep(0.2)  # let the burst's IDLE interrupt fire and the stat update land
    mid = _stat(plc, channel)
    assert mid["idle"] > before["idle"], f"idle event not counted after a burst on {channel}: {before} -> {mid}"

    bench_serial.send_break(0.01)
    time.sleep(0.2)
    after = _stat(plc, channel)
    assert after["frame_err"] > mid["frame_err"], (
        f"frame error event not counted after send_break() on {channel}: {mid} -> {after}"
    )


@pytest.mark.parametrize("channel", ["rs232", "rs485", "rs422"])
def test_init_rejects_zero_baud(plc, channel: str) -> None:
    out = plc.run(f"serial_hal init {channel} 0")
    assert "bad baud" in out, f"serial_hal init {channel} 0 should be rejected, got: {out!r}"


# No HIL regression test for bug #7's NULL-on-failure path: ST's HAL_UART_Init() doesn't
# actually validate baud achievability (confirmed on hardware -- even 100000000 baud returns
# HAL_OK, it just silently produces a nonsensical BRR divisor), and nothing else reachable
# through this CLI makes HAL_UART_Init fail. The fix (checking its return value instead of
# ignoring it) is still correct defensive code -- verified by reading it, not independently
# HIL-triggerable with this HAL.


@pytest.mark.parametrize("channel", ["rs232", "rs485", "rs422"])
def test_repeated_init_deinit_is_stable(plc, channel: str) -> None:
    """No leak/wedge across repeated init/deinit cycles on the same channel -- exercises the
    re-init-without-deinit-first path in cmd_init too (serial_hal_test.c calls
    rhs_hal_serial_deinit() itself when already running, same as usb_bridge_serial.c would
    need to handle a reconfigure)."""
    _skip_if_channel_unsupported(channel)
    for _ in range(5):
        out = plc.run(f"serial_hal init {channel} {BAUD}")
        assert "started" in out, f"serial_hal init {channel} failed mid-cycle: {out!r}"
        out = plc.run(f"serial_hal deinit {channel}")
        assert "stopped" in out, f"serial_hal deinit {channel} failed mid-cycle: {out!r}"

    # And once more without an explicit deinit in between, relying on cmd_init's own
    # re-init-if-already-running path.
    assert "started" in plc.run(f"serial_hal init {channel} {BAUD}")
    assert "started" in plc.run(f"serial_hal init {channel} {BAUD}")
    plc.run(f"serial_hal deinit {channel}")


@pytest.mark.parametrize("channel", ["rs232", "rs485", "rs422"])
def test_deinit_during_active_dma_tx_is_safe(plc, channel: str, request: pytest.FixtureRequest) -> None:
    """Regression test for bug #9 (rhs_hal_serial_deinit() didn't stop an active DMA TX
    stream before tearing the channel down). Every other DMA TX test in this module calls
    `dma_tx`, which always busy-waits for completion before returning -- nothing could ever
    reach a FOLLOWING `deinit` command while a transfer was still genuinely in flight. This
    uses `dma_tx_start` (serial_hal_test.c's non-blocking twin of `dma_tx`) at a deliberately
    low baud to open a wide, reliable window (16 bytes @ 300 baud takes ~0.53s to clear the
    wire -- comfortably longer than one RTT command round trip), then issues `deinit`
    immediately while the DMA is still actually transferring -- it must complete cleanly (not
    hang/crash), and the channel must come back up and work normally afterward, not be left
    wedged by the interrupted transfer. 16 bytes, not 255: the CLI's own input line buffer
    (cli.c's MAX_LINE_LENGTH=64) silently truncates anything longer -- see
    test_dma_tx_sustained_many_rounds's identical note."""
    _skip_if_channel_has_no_dma(channel)
    bench_serial: pyserial.Serial = request.getfixturevalue(f"{channel}_serial")

    low_baud = 300
    bench_serial.baudrate = low_baud
    out = plc.run(f"serial_hal init {channel} {low_baud}")
    assert "started" in out, f"serial_hal init {channel} {low_baud} failed: {out!r}"

    out = plc.run(f"serial_hal dma_tx_start {channel} {'aa' * 16}")
    assert "dma tx started" in out, f"serial_hal dma_tx_start {channel} failed: {out!r}"

    out = plc.run(f"serial_hal deinit {channel}")
    assert "stopped" in out, (
        f"deinit while a DMA TX was still genuinely in flight did not complete cleanly on {channel}: {out!r}"
    )

    # Must come back up cleanly afterward -- not wedged by the transfer deinit() interrupted.
    bench_serial.baudrate = BAUD
    _init_channel(plc, channel)
    bench_serial.reset_input_buffer()
    out = plc.run(f"serial_hal tx {channel} 48656c6c6f")  # "Hello"
    assert "tx sent" in out, f"serial_hal tx {channel} failed after deinit-during-DMA-TX: {out!r}"
    data = bench_serial.read(5)
    assert data == b"Hello", (
        f"{channel} did not recover cleanly after deinit interrupted an active DMA TX: {data!r}"
    )


@pytest.mark.parametrize("channel", ["rs232", "rs485", "rs422"])
def test_byte_mode_rx_queue_overflow_is_counted_and_recoverable(
    plc, channel: str, request: pytest.FixtureRequest
) -> None:
    """SERIAL_HAL_TEST_RX_QUEUE_LEN (64) is a software queue inside the test harness itself,
    independent of rhs_hal_serial's own DMA ring buffer -- nothing else in this module
    deliberately overflows it. Flood more bytes than the queue can hold with no `rx` call in
    between to drain it: serial_hal_test_rx_isr's rhs_message_queue_put(..., 0) is
    non-blocking, so this must show up as rx_queue_drops incrementing (not a crash/wedge of
    the byte-mode RX path), and the channel must still work normally afterward."""
    bench_serial: pyserial.Serial = request.getfixturevalue(f"{channel}_serial")
    _init_channel(plc, channel)

    before = _stat(plc, channel)
    # Well past the 64-deep queue, one uninterrupted burst -- generously oversized (not just
    # 65-ish) so a few corrupted/lost bytes from ordinary line noise (e.g. RS485's bench
    # adapter being shared with a second PLC on this stand) still leave no doubt the queue
    # was flooded.
    payload = bytes(i & 0xFF for i in range(300))
    bench_serial.write(payload)
    bench_serial.flush()
    time.sleep(0.3)  # let the whole burst land -- deliberately no `rx` call in between

    after = _stat(plc, channel)
    assert after["rx_drops"] > before["rx_drops"], (
        f"flooding {len(payload)} bytes with no drain in between never counted a queue drop "
        f"on {channel}: {before} -> {after}"
    )

    # Still functional afterward: drain whatever the queue held, then prove a fresh exchange works.
    plc.run(f"serial_hal rx {channel}")
    bench_serial.reset_input_buffer()
    bench_serial.write(b"Hi!!")
    bench_serial.flush()
    hexdump = _poll_rx_hex(plc, channel, "48692121")
    assert "48692121" in hexdump, f"{channel} did not recover after an rx_queue overflow: {hexdump!r}"


def test_concurrent_multi_channel_dma_rx(plc, request: pytest.FixtureRequest) -> None:
    """Every other DMA test in this module exercises exactly one channel at a time. A real
    deployment can run RS232 and (RS422 on BMPLC_M / RS485 on BMPLC_XL) simultaneously -- both
    channels sit on separate UARTs/DMA controllers, but share rhs_hal_serial's single
    dispatch table and rhs_hal_interrupt's single ISR-registration mechanism, so nothing
    before this proved the two don't cross-talk when both are genuinely running DMA RX at the
    same time. Reuses _DMA_CHANNELS_BY_PLC (the exact pair each platform actually has DMA on)
    rather than introducing a second mapping."""
    plc_type = os.environ.get("PLC_TYPE")
    pair = _DMA_CHANNELS_BY_PLC.get(plc_type)
    if pair is None:
        pytest.skip(f"no known two-DMA-channel pair for {plc_type or '(desk board)'}")
    chan_a, chan_b = pair
    bench_a: pyserial.Serial = request.getfixturevalue(f"{chan_a}_serial")
    bench_b: pyserial.Serial = request.getfixturevalue(f"{chan_b}_serial")

    _init_channel(plc, chan_a)
    _init_channel(plc, chan_b)
    out = plc.run(f"serial_hal dma_rx_start {chan_a}")
    assert "dma rx started" in out, f"serial_hal dma_rx_start {chan_a} failed: {out!r}"
    out = plc.run(f"serial_hal dma_rx_start {chan_b}")
    assert "dma rx started" in out, f"serial_hal dma_rx_start {chan_b} failed: {out!r}"

    payload_a = bytes(range(0, 200, 2))  # 100 distinct even bytes
    payload_b = bytes(range(1, 200, 2))  # 100 distinct odd bytes -- can't be confused with A's
    bench_a.write(payload_a)
    bench_a.flush()
    bench_b.write(payload_b)
    bench_b.flush()

    crc_a, count_a = _poll_dma_rx_crc(plc, chan_a, len(payload_a), timeout=5.0)
    crc_b, count_b = _poll_dma_rx_crc(plc, chan_b, len(payload_b), timeout=5.0)

    assert count_a == len(payload_a) and crc_a == zlib.crc32(payload_a), (
        f"{chan_a} (count={count_a}) did not receive its own payload correctly while {chan_b} "
        f"was concurrently active"
    )
    assert count_b == len(payload_b) and crc_b == zlib.crc32(payload_b), (
        f"{chan_b} (count={count_b}) did not receive its own payload correctly while {chan_a} "
        f"was concurrently active"
    )
