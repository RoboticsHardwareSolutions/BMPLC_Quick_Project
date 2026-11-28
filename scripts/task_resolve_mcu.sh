#!/usr/bin/env bash
# MCU is 1:1 with PLC_TYPE -- used by Taskfile.yml so `task flash`/`test:*` never need an
# explicit MCU= argument.
set -euo pipefail

case "$1" in
    BMPLC_M) echo STM32F103RE ;;
    BMPLC_XL) echo STM32F765ZG ;;
    G0B1) echo STM32G0B1KC ;;
    *)
        echo "task_resolve_mcu.sh: unknown PLC_TYPE '$1'" >&2
        exit 1
        ;;
esac
