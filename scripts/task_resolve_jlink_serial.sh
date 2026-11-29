#!/usr/bin/env bash
# Resolves a J-Link serial for Taskfile.yml's flash/test:* tasks, so a human/CI only needs to
# pass JLINK_SERIAL explicitly for G0B1 (a "board on the desk", no testbench.toml entry --
# same convention as root conftest.py's io_config fixture). An explicit override (arg 2) always
# wins, same precedence conftest.py gives JLINK_SERIAL over testbench.toml.
set -euo pipefail

plc_type="$1"
override="${2:-}"

if [ -n "$override" ]; then
    echo "$override"
    exit 0
fi

case "$plc_type" in
    BMPLC_M) key=plc_m ;;
    BMPLC_XL) key=plc_xl ;;
    G0B1)
        echo "task_resolve_jlink_serial.sh: G0B1 has no testbench.toml entry (board on the desk) -- pass JLINK_SERIAL=<serial>" >&2
        exit 1
        ;;
    *)
        echo "task_resolve_jlink_serial.sh: unknown PLC_TYPE '$plc_type'" >&2
        exit 1
        ;;
esac

uv run python3 -c "
import tomllib
with open('testbench/testbench.toml', 'rb') as f:
    d = tomllib.load(f)
print(d['targets']['$key']['jlink_serial'])
"
