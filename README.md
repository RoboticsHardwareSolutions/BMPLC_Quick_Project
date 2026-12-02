# BMPLC Quick Project

Firmware project for the **BareMetal PLC** controllers: one C11 code base, the board selected at
CMake configure time, built on the [RHS BareMetalCore](https://github.com/RoboticsHardwareSolutions/RHS-BareMetalCore)
framework (FreeRTOS, SEGGER RTT logging and CLI, STM32 HAL, Mongoose networking, TinyUSB).
Clone it, add your application under `user_apps/`, flash, debug over SWD with RTT — that is the
whole workflow.

| Board | MCU | On board | Repository |
|---|---|---|---|
| **BMPLC_M** | STM32F103RE, Cortex-M3 @ 72 MHz, 64 KB RAM / 512 KB flash | CAN, RS232 / RS485 / RS422, USB device, I2C EEPROM, 5 relay + 5 discrete outputs, 5 inputs | [BareMetal-PLC-M](https://github.com/RoboticsHardwareSolutions/BareMetal-PLC-M) |
| **BMPLC_XL** (default) | STM32F765ZG, Cortex-M7 @ 216 MHz, 512 KB RAM / 1 MB flash + 16 MB QSPI | Fast Ethernet, CAN, RS232 / RS485, USB device, RTC, speaker, 5 relay + 5 discrete outputs, 5 inputs | [BareMetal-PLC-XL](https://github.com/RoboticsHardwareSolutions/BareMetal-PLC-XL) |
| `G0B1` | STM32G0B1KC, Cortex-M0+ | evaluation board (`toolchains/g0b1.cmake`): ADC, I2C EEPROM, USB bridge | — |

## Documentation

The full user documentation is maintained in the
[**BareMetal PLCs Vault**](https://roboticshardwaresolutions.github.io/BareMetal-PLCs-Vault/) and
published at roboticshardwaresolutions.github.io/BareMetal-PLCs-Vault:

- [Firmware Overview](https://roboticshardwaresolutions.github.io/BareMetal-PLCs-Vault/firmware/firmware-overview) —
  layers, start-up sequence, how code is registered, per-board feature flags, build types
- [Getting Started](https://roboticshardwaresolutions.github.io/BareMetal-PLCs-Vault/firmware/getting-started) —
  toolchain per OS, building from the command line and from VS Code, flashing
- [Debugging](https://roboticshardwaresolutions.github.io/BareMetal-PLCs-Vault/firmware/debugging) —
  RTT CLI reference, J-Link locally and over the network, Black Magic Probe
- [Creating an Application](https://roboticshardwaresolutions.github.io/BareMetal-PLCs-Vault/firmware/creating-an-application) —
  services, start-up hooks, records, logging, HAL modules
- [Testing](https://roboticshardwaresolutions.github.io/BareMetal-PLCs-Vault/firmware/testing) —
  on-target `runit` tests, HIL `pytest` suites, firmware test profiles, `task` runner, CI
- [HIL Test Bench](https://roboticshardwaresolutions.github.io/BareMetal-PLCs-Vault/firmware/hil-test-bench) —
  the hardware-in-the-loop stand: wiring, `testbench.toml`, `io_hub` daemon

In-repo references: the [RHS core README](https://github.com/RoboticsHardwareSolutions/RHS-BareMetalCore/blob/main/README.md)
(module index, CMake integration), [core/README.md](core/README.md) (board glue file map),
[`CHANGELOG.md`](CHANGELOG.md).

## Quick start

### Prerequisites

- CMake ≥ 3.24 and the **ARM GNU toolchain** (`arm-none-eabi-gcc`, `-gdb`): `brew install --cask gcc-arm-embedded`
  on macOS, the ARM developer site's installer on Windows/Linux (or your distribution's package).
- **SEGGER J-Link** software (`JLinkGDBServerCLExe` / `JLinkExe`) — the controllers carry an
  on-board debugger; the `cortex-debug` extension and the test harness both drive it.
- **VS Code** — opening the folder offers the recommended extensions (`.vscode/extensions.json`:
  CMake Tools, Cortex-Debug, RTOS Views, …). Any CMake-capable IDE works; CLion and STM32CubeIDE
  users configure with the same `-DPLC_TYPE=…`.
- Optional, for the test harness only: Python ≥ 3.14 with [`uv`](https://docs.astral.sh/uv/) and
  [`go-task`](https://taskfile.dev).

### Clone

```sh
git clone --recursive https://github.com/RoboticsHardwareSolutions/BMPLC_Quick_Project.git
```

### Build

The board is chosen with the `PLC_TYPE` cache variable — `BMPLC_XL` (the checked-in default),
`BMPLC_M` or `G0B1`. It selects `toolchains/<board>.cmake`, the feature-flag matrix in
`toolchains/common.cmake` and the linker script.

```sh
cmake -S . -B build/bmplc_xl -DPLC_TYPE=BMPLC_XL -DCMAKE_BUILD_TYPE=Debug
cmake --build build/bmplc_xl
```

Outputs land in the build directory: `bmplc.elf`, `bmplc.hex`, `bmplc.bin`, `bmplc.map`; the
linker prints the flash/RAM usage. Build types: `Debug` (no optimisation, **device tests compiled
in**), `Release` (`-Ofast`), `RelWithDebInfo`, `MinSizeRel`, `MinOptDebInfo` (`-Og -g`).

In VS Code with CMake Tools: let it configure, pick the kit, build. To switch boards, change the
`PLC_TYPE` default in the root `CMakeLists.txt` (the CMake Tools configure passes no board) or add
`-DPLC_TYPE=…` to `cmake.configureSettings`, then configure again. Every configure regenerates
`.vscode/settings.json` (firmware path, device name, SVD) from `.vscode/example/settings.json.in`,
so the debug configurations always point at the current board.

### Flash and debug

Every `Launch …` configuration flashes the ELF and opens the RTT console; the `Attach …` ones connect to a target that is already running:

| Configuration | Use when |
|---|---|
| `Launch (SEGGER JLink)` / `Attach (SEGGER JLink)` | the controller is plugged into this computer (SWD via the on-board debugger) |
| `Launch FW with RTT` / `Attach FW with RTT` (`BlackMagic Probe`) | a Black Magic Probe is the debugger; its RTT terminal is started by a pre-launch task |
| `Launch (Remote SEGGER JLink)` / `Attach (…)` | a `JLinkRemoteServer` is already running on the machine the controller is plugged into |
| `Launch (Remote SEGGER JLink with setup on host)` | same, and the `RemoteDebugSetup` task starts `JLinkRemoteServer` over SSH first |

Without an IDE: `uv run bml flash build/bmplc_xl/bmplc.bin --serial <J-Link serial> --mcu STM32F765ZG`
([bmlab-toolkit](https://pypi.org/project/bmlab-toolkit/)), or any J-Link tool that loads `bmplc.hex`.

### The RTT command line

Once the firmware runs, the RTT channel is a small CLI (the Cortex-Debug RTT console,
`JLinkRTTClient`, or `JLinkExe -device … -if swd` then terminal emulation). `?` lists what the
current build registered:

| Command | Action |
|---|---|
| `?` | list every registered command |
| `uptime`, `free` | uptime, free heap |
| `top [ms]` | per-thread name, state, priority, CPU % over the interval, minimum free stack |
| `log`, `log <0-6>`, `log -e <tag>`, `log -ue <tag>` | show / set the log level, exclude / re-enable a tag |
| `info`, `uid` | project and submodule versions, device unique ID |
| `reset`, `crash`, `hardfault` | reset; deliberately crash / fault to exercise the crash path |
| `can_open -f/-e/-c/-l <id>`, `-s <id> [b0..b7]`, `-m` | CANopen frame filter and send (boards with `RHS_SERVICE_CAN_OPEN`) |
| `usb <can\|rs232\|rs485\|rs422\|eth> [bridge\|app\|both] [baud]`, `usb stop`, `usb state` | USB bridge to a board device (boards with `RHS_SERVICE_USB_BRIDGE`) |
| `eeprom_test`, `mem_test`, `records_test`, `flash_ex_test`, `io`, `exti`, `adc_test`, `can_hal`, `serial_hal`, `slcan_test`, `usb_mount_test`, … | device tests — Debug builds only, per board and test profile |

## Project layout

```
BMPLC_Quick_Project/
├── CMakeLists.txt          PLC_TYPE -> toolchains/<board>.cmake; includes rhs.cmake; the bmplc target
├── main.c                  HAL_Init, SystemClock_Config per board, init_task starts RHS_SERVICES[], scheduler
├── core/                   board glue: FreeRTOSConfig.h, HAL/TinyUSB/Mongoose/CANopen configs, syscalls  (core/README.md)
├── toolchains/             plc_m / plc_xl / g0b1 board files, common.cmake (RHS_* flag matrix),
│                           test_profile.cmake (TEST_PROFILE overlay), linker scripts, SVD files
├── user_apps/              applications: a service and/or a start-up hook per directory
├── user_tests/             on-target tests; those needing the bench also have a HIL pytest suite under testbench/
├── frontend/               web UI + JSON API served by the net service (packed into the firmware)
├── testbench/              HIL stand: io_hub daemon, pyhil helpers, testbench.toml  (testbench/io_hub/README.md)
├── .vscode/                launch.json, tasks.json, extensions.json, settings template
├── Taskfile.yml            go-task runner: build / flash / test per (board, test profile)
├── conftest.py, pyproject.toml   pytest HIL harness
└── thirdparty/             submodules — rhs (RHS BareMetalCore), FreeRTOS, CMSIS/HAL, TinyUSB, Mongoose, co_stack, RTT …
```

`user_apps/` currently holds two example applications (`cdc_net_hello_rhs`, `eth_net_hello_rhs`)
that are **not built** — they claim the USB / Ethernet device at boot and conflict with the
`usb_bridge` service; `user_apps/CMakeLists.txt` explains why.

## Writing an application

An application is a directory with a library and one registration call. The build generates
`applications.c` from these calls — there is no central list to edit.

```cmake
# user_apps/blink/CMakeLists.txt
cmake_minimum_required(VERSION 3.24)
project(blink C)
set(CMAKE_C_STANDARD 11)

add_library(${PROJECT_NAME} STATIC blink.c)
target_include_directories(${PROJECT_NAME} PUBLIC $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}>)
target_link_libraries(${PROJECT_NAME} PRIVATE rhs rhs_hal)   # + service targets: cli, usb_bridge, ...

service(blink_srv "blink" 1024)   # a FreeRTOS task; or start_up(fn) for a hook that registers CLI commands
```

```c
/* user_apps/blink/blink.c */
#include <stdlib.h>
#include "rhs.h"
#include "rhs_hal.h"         // the PLCs' digital I/O (OUT0_ON(), ...) comes in through rhs_hal.h (RHS_BSP_IO)
#include "cli.h"

#define TAG "blink"

static volatile bool running = true;

// the service: a FreeRTOS task that never returns
static int32_t blink_srv(void* context)
{
    (void) context;
    RHSMutex* mutex = rhs_mutex_alloc(RHSMutexTypeNormal);
    rhs_assert(mutex != NULL);

    RHS_LOG_I(TAG, "hello from blink");
    for (bool on = false;; on = !on)
    {
        rhs_mutex_acquire(mutex, RHSWaitForever);
        if (running)
        {
            if (on) OUT0_ON(); else OUT0_OFF();
        }
        rhs_mutex_release(mutex);
        rhs_delay_ms(500);
    }
}

// a CLI command that the hook below registers: `blink on` / `blink off`
static void blink_cli(char* args, void* context)
{
    (void) context;
    if (args && strstr(args, "on") == args) running = true;
    else if (args && strstr(args, "off") == args) running = false;
    printf("blink is %s\r\n", running ? "on" : "off");
}

// the start-up hook: runs once after every service has been started
void blink_start_up(void)
{
    Cli* cli = rhs_record_open(RECORD_CLI);   // blocks until the cli service exists
    cli_add_command(cli, "blink", blink_cli, NULL);
    rhs_record_close(RECORD_CLI);
}
```

Register either `service(blink_srv "blink" 1024)`, or `start_up(blink_start_up)`, or both —
one per line, in any order. Add the directory in `user_apps/CMakeLists.txt`, build, and check
`top`: `blink` is running, `?` lists `blink`. HAL modules (`rhs_hal_can`, `rhs_hal_serial`,
`rhs_hal_i2c`, …) are linked the same way; which ones exist is decided by the board's flags in
`toolchains/common.cmake`. Details and a test walk-through:
[Creating an Application](https://roboticshardwaresolutions.github.io/BareMetal-PLCs-Vault/firmware/creating-an-application).

## Testing

- **On-target tests** (`user_tests/<name>/`): `test(fn)` registers a function the loader runs at
  boot — in this project it registers the test's CLI command, so the [runit](https://github.com/RoboticsHardwareSolutions/runit)
  assertions (`runit_assert`, `runit_eq`, …, one `REPORT` line) run on demand. Compiled into Debug
  builds only.
- **HIL tests** (`user_tests/<name>/testbench/*.py`): `pytest` drives the board over RTT and the
  hardware-in-the-loop stand (`testbench/io_hub`, Modbus RTU I/O, CAN / serial / Ethernet
  adapters) from the host. `uv sync` installs the harness; without a board on the bench every HIL
  test skips.
- **Test profiles**: `user_tests/` does not fit one BMPLC_M firmware, so `TEST_PROFILE`
  (`full`, `core`, `can`, `usb`, `serial`, `eth`) selects a subset per build —
  `toolchains/test_profile.cmake`.
- **Runner**: `task build PLC_TYPE=BMPLC_M PROFILE=can`, `task test:profile PLC_TYPE=BMPLC_M PROFILE=can`,
  `task test:matrix` — exactly what CI runs.
- **CI**: [`.github/workflows/hil.yml`](.github/workflows/hil.yml) runs `task test:profile` for
  `BMPLC_M × {core, can, usb, serial, eth}` and `BMPLC_XL × full` on a self-hosted runner attached
  to the bench (push to any branch, or manual dispatch).

Profiles, fixtures and environment variables: [Testing](https://roboticshardwaresolutions.github.io/BareMetal-PLCs-Vault/firmware/testing).
