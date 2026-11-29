"""Standalone, out-of-process worker holding ONE J-Link/RTT session for a second physical board
(BMPLC_M, TEST_PROFILE=can) used as a wire-rate CAN traffic generator in
test_usb_bridge_can_bridge_hal_load.py.

Why a separate process rather than a second object in the same pytest process: confirmed on this
stand that the J-Link DLL this `pylink` build talks to does not support two independently-opened
`pylink.JLink()` objects live in one process at once -- the second `open()` can't even see the
emulator the first one already holds, and closing one while the other is open was observed to
segfault the interpreter. Two separate OS processes, each with its own single J-Link connection,
work fine side by side. See also `testbench.pyhil.jlink.avoid_multi_emulator_prompt()`: with BOTH
boards' J-Links physically attached, the *blind* `open()` bmlab_toolkit's `connect_target()` does
before re-opening with an explicit serial can't resolve the ambiguity itself and pops a native
"select emulator" GUI window -- fatal on an unattended host. Applied here too, since this process
also calls `connect_target()` (via `flash()`/`start_rtt()`) while both emulators are attached.

Protocol: newline-delimited JSON on stdin/stdout, flushed after every line.
    stdin  (request):  {"cmd": "<RTT command text>", "timeout": <float>, "expect": <str, optional>}
                        {"cmd": "__quit__"}  -- clean shutdown
    stdout (response):  one line at startup: {"ready": true} or {"ready": false, "error": "..."}
                         one line per request: {"ok": true, "text": "..."} or {"ok": false, "error": "..."}

`expect` selects `PlcRtt.run_until()` over plain `PlcRtt.run()` (see testbench/pyhil/rtt.py) for
commands whose answer can arrive after the usual quiet-period cutoff.

Usage: python can_hal_generator_proc.py <jlink_serial> <mcu> <bin_path>
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT))

from bmlab_toolkit import JLinkProgrammer  # noqa: E402
from testbench.pyhil.jlink import avoid_multi_emulator_prompt, disable_jlink_dialogs  # noqa: E402
from testbench.pyhil.rtt import PlcRtt  # noqa: E402


def _emit(obj: dict) -> None:
    print(json.dumps(obj), flush=True)


def main() -> int:
    if len(sys.argv) != 4:
        _emit({"ready": False, "error": f"usage: {sys.argv[0]} <jlink_serial> <mcu> <bin_path>"})
        return 2
    serial = int(sys.argv[1])
    mcu = sys.argv[2]
    bin_path = sys.argv[3]

    disable_jlink_dialogs()
    avoid_multi_emulator_prompt()

    programmer = JLinkProgrammer(serial=serial)
    try:
        if not programmer.flash(bin_path, mcu=mcu):
            _emit({"ready": False, "error": f"flashing {bin_path} to {mcu} (serial {serial}) failed"})
            return 1
        if not programmer.start_rtt(mcu=mcu, reset=True):
            _emit({"ready": False, "error": f"RTT start failed for {mcu} (serial {serial})"})
            return 1
    except Exception as e:  # noqa: BLE001 -- report any setup failure back over the protocol, not a traceback
        _emit({"ready": False, "error": str(e)})
        return 1

    rtt = PlcRtt(programmer)
    _emit({"ready": True})

    try:
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            req = json.loads(line)
            cmd = req.get("cmd")
            if cmd == "__quit__":
                break
            timeout = float(req.get("timeout", 5.0))
            expect = req.get("expect")
            try:
                text = rtt.run_until(cmd, expect, timeout=timeout) if expect else rtt.run(cmd, timeout=timeout)
                _emit({"ok": True, "text": text})
            except Exception as e:  # noqa: BLE001 -- one bad command must not kill the worker process
                _emit({"ok": False, "error": str(e)})
    finally:
        programmer.stop_rtt()
        programmer.disconnect_target()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
