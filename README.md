# BMPLC Quick Project

## Hardware
- [BMPLC_M](https://github.com/RoboticsHardwareSolutions/BareMetal-PLC-M)
- [BMPLC_XL](https://github.com/RoboticsHardwareSolutions/BareMetal-PLC-XL)
- [User Documentation](https://roboticshardwaresolutions.github.io/BareMetal-PLCs-Vault/)

## Firmaware
### Cloning source code

```sh
git clone --recursive https://github.com/RoboticsHardwareSolutions/BMPLC_Quick_Project.git
```

### Building firmware

**Necessary tools:**
- cmake
- arm-none-eabi-gcc
- VSCode

**Steps:**
- Open project in VSCode
- Install all recommended extensions
- In root cmake file, set the `BMPLC_M` (by default) or `BMPLC_XL` variable to the desired hardware
- Build cmake project
- Plug in the BMPLC to your computer by USB
- Start debugging
    - *Launch (SEGGER JLink)* - Use this option to start a debugging session with J-Link when the target device is connected directly to your computer.
    - *Attach (SEGGER JLink)* - Use this option to attach the debugger to an already running target device using J-Link.
    - *Launch (Remote SEGGER JLink)* - Use this option to start a remote debugging session with J-Link. This is useful when the target device is connected to a remote machine or when you want to debug over the network.
    - *Attach (Remote SEGGER JLink)* - Use this option to attach the debugger to an already running target device using J-Link over the network.
    - *Launch (Remote SEGGER JLink with setup on host)* - Same as above, but also starts the `JLinkRemoteServer` on the remote host for you.
    - *Launch FW with RTT (BlackMagic Probe)* / *Attach FW with RTT (BlackMagic Probe)* - Same as the SEGGER JLink options above, but for a Black Magic Probe debugger.

**Remote debugging**
If you need to debug a target device that is not directly connected to your computer, you can use the remote debugging options. Make sure the target device is properly configured for remote debugging and accessible over the network:
On remote system, run the J-Link GDB Server with the appropriate parameters to allow remote connections.
```sh
./JLinkRemoteServer -nogui -select usb=772440172 -USB -device STM32F103RE -endian little -speed 4000 -if swd -rtos GDBServer/RTOSPlugin_FreeRTOS.so
```
Use the `-device STM32F103RE` for BMPLC_M or `-device STM32F765ZG` for BMPLC_XL.

Then, in VSCode, select the "Launch Remote jlink" or "Attach Remote jlink" option and provide the necessary connection details (IP address and port number) to connect to the remote J-Link GDB Server.

### Directory `core`
Detailed file-by-file description is available in [core/README.md](core/README.md).

### Features
**RTT CLI**
After launching the debugging session, you can view the RTT log in the "RTT Viewer" tab in VSCode. This allows you to see real-time logs and debug messages from your application.
![alt text](/documentation/images/rtt_vscode.png)

You can use the RTT CLI without vscode by using the `JLinkRTTClient` tool. This tool allows you to interact with the RTT log directly from the command line. You can use it to send commands, view logs, and perform other debugging tasks.
![alt text](/documentation/images/rtt_by_jlink.png)

**Commands:**
- `?` - List all available commands
- `uptime` - shows the uptime of the system
- `free` - shows the amount of free memory available in the system
- `log` - shows and set log level
- `reset` - resets the system
- `uid` - shows the unique identifier of the system
- `top` - shows the top tasks running in the system
- `crash` - deliberately crashes the system (for testing the fault/assert path)
- `hardfault` - deliberately triggers a HardFault (for testing the fault handler)
- `info` - shows build/version info
- `can_open`:
  - `-f <id>`: Add a CAN ID to the filter list
  - `-e <id>`: Remove a CAN ID from the filter list
  - `-c`: Clear the filter list
  - `-l`: List all CAN IDs in the filter list
  - `-s <id>`: Send a CAN package with the specified ID
  - `-m`: Show this manual
- `usb <can|rs232|rs485|eth|ethernet> [bridge|app|both] [baud]` - start a USB bridge for the given interface (default mode: `bridge`)
  - `usb stop` - stop the running bridge
  - `usb state` - show the running bridge's state/counters
- `mem_test` - performs a memory test


### Creating a new application
1. Create a new folder in the project
2. Create a new CMakeLists.txt file in the folder with the following content:
```cmake
cmake_minimum_required(VERSION 3.24)
project(new_app C)
set(CMAKE_C_STANDARD 11)

add_library(${PROJECT_NAME} STATIC new_app.c) # Replace `new_app.c` with your source file

target_include_directories(
        ${PROJECT_NAME} PUBLIC
        $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}>
) # Include the current directory for the new app

target_link_libraries(
        ${PROJECT_NAME}
        PRIVATE
        rhs
        rhs_hal
        RTT
) # Link against the necessary libraries (serial, can, can_open, notification, etc.)

service(new_app "new_app" 1024)
``` 
`service(new_app "new_app" 1024)` registers the new application as a service with a stack size of 1024 bytes. You can adjust the stack size as needed.
First parameter is the name of the service (this is infinite body of your service), second is the name of the application, and third is the stack size.

3. Create a new source file in the same folder with the same name as the project (e.g., `new_app.c`) and implement your application logic.
```c
#include "rhs.h"
#include "rhs_hal.h"

#define TAG "new_app"

struct NewApp
{
    RHSMutex*  mutex;
    // Add other members as needed
};

NewApp* app_alloc(void)
{
    NewApp* app   = malloc(sizeof(NewApp)); // Allocate memory for the application structure
    app->mutex = rhs_mutex_alloc(RHSMutexTypeNormal); // Allocate a mutex for synchronization
    return app;
}

int32_t new_app(void* context)
{
    NewApp* app = app_alloc();

    // Example: Log a message
    RHS_LOG_I(TAG, "Hello from new_app!");

    for (;;)
    {
        // Your application logic here
        
        // Sleep for a while to avoid busy-waiting
        rhs_delay(1000);
    }
}
```

4. Use tools of rhs_core for your application logic:
   - `RHS_LOG_I(TAG, "message")` - Logs an informational message.
   - `rhs_delay(ms)` - Delays the execution for a specified number of milliseconds.
   - `rhs_mutex`, `rhs_semaphore`, `rhs_queue` etc. - Use these for synchronization and communication between tasks. See the [RHS core documentation](/thirdparty/rhs/README.md) for more details on these tools.
5. Now you can build the project, run your new application on the BMPLC hardware and see it in action by using in RTT `top` command.

### Creating tests
To create tests for your application, you can follow these steps:
1. Create a new folder in the project for your tests.
2. Create a new CMakeLists.txt file in the folder with the following content:
```cmake
# Standard CMake file for new library

# in the end of the file
start_up(new_test_start_up)
```
3. Create a new source file in the same folder with the same name as the project (e.g., `new_test.c`) and implement your test logic.
```c
#include <stdlib.h>
#include <string.h>
#include <stdbool.h>
#include <stdint.h>
#include "rhs.h"
#include "rhs_hal.h"

#define TAG "new_test"

void new_test(char* args, void* context) 
{
    // This function will be called when the "new_test" command is executed in the CLI
    // You can use the args parameter to get the arguments passed to the command
    if (args == NULL || strlen(args) == 0)
    {
        RHS_LOG_E(TAG, "No arguments provided for new_test");
        return;
    }

    // Example: Log the received arguments
    RHS_LOG_I(TAG, "Running new_test with args: %s", args);
}

void new_test_start_up(void) // This function add callback for your test to CLI
{
    cli_add_command("new_test", new_test, NULL);
}
```

### Creating HIL tests
Device tests (above) only exercise on-device logic reachable from the RTT CLI. **HIL
(Hardware-in-the-Loop) tests** are for anything that needs the physical test bench —
toggling a PLC's inputs, reading back its outputs/keys, powering a board on/off,
driving CAN/RS232/RS485/RS422 — via the `testbench/io_hub` daemon, with `pytest`
driving both the bench and the board (over RTT, via `bmlab-toolkit`) from the host.

**Layout:** each HIL test gets its own folder under `user_tests/<name>/` with two
subfolders:
- `target/<name>.c` — the on-device side. Same pattern as "Creating tests" above
  (register a `cli_add_command` via a `start_up` hook) but typically without the
  `runit` pass/fail framework, since the bench — not the device — judges pass/fail.
  See `user_tests/io_test/target/io_test.c` for the reference implementation (an `io`
  RTT command to read `IN0-4` and drive `OUT0-4`/`KEY0-4`).
- `testbench/<name>.py` — the host-side `pytest` test. See
  `user_tests/io_test/testbench/io_test.py` for a complete worked example;
  `user_tests/exti_test/` is the same pattern applied to hardware interrupts —
  it counts EXTI edges on `IN0-4` (via the `exti` RTT command) instead of
  polling levels, proving the EXTI routing/NVIC/mask path per pin.

**One-time setup:**
- `uv sync` from the repo root (installs `pytest`, `bmlab-toolkit`, `pynng`).
- SEGGER J-Link software installed (`JLinkExe`/`libjlinkarm` on your `PATH`/library
  path) — **run any J-Link tool once interactively first** (e.g. `JLinkExe`) and
  accept whatever activation/firmware-update dialog it shows; `pylink`/`bmlab-toolkit`
  calls block silently waiting on that same dialog otherwise, which looks exactly
  like a hang.
- The bench wired up per `testbench/testbench.toml` (see `testbench/io_hub/README.md`
  for the Modbus/USB-port layout) and built once: `cmake --build
  testbench/io_hub/build --target testbench`.

**Fixtures** (root `conftest.py` — read it for full details/scopes):

| Fixture | Scope | Gives you |
|---|---|---|
| `io_config` | session | resolved `PLC_TYPE`/`JLINK_SERIAL`/`MCU`/paths from env vars + `testbench.toml` |
| `io_hub_daemon` | session | the running `io_hub` daemon (started/stopped for you; reused if one's already up) |
| `tb_client` | session | `TestbenchClient` — IPC read/write of the bench's Modbus coils/bits |
| `tb_labels` | session | `TestbenchLabels` — label ⟷ bit/coil address lookup from `testbench.toml` |
| `plc_power` | module | powers on + USB-enables the PLC under test before your tests, off after |
| `plc` | module | flashes (if `PLC_BIN` set) + connects RTT, yields a `PlcRtt` (`run`/`read_inputs`/`set_out`/`set_key`); resets pins + disconnects after |

Never talk to the bench or the daemon any other way (no shelling out to the
`testbench` CLI, no raw Modbus) — `tb_client`/`tb_labels` are the only supported
path, and the daemon is the only process allowed to hold the bench's serial port.

**Minimal example** (`user_tests/<name>/testbench/<name>.py`):
```python
import os
import pytest

pytestmark = [
    pytest.mark.skipif(
        not os.environ.get("PLC_TYPE"),
        reason="HIL tests require hardware: set PLC_TYPE=BMPLC_M|BMPLC_XL",
    ),
    pytest.mark.profile_core,  # or profile_can / profile_usb -- see "Test profiles" below
]

def test_out0_reaches_bench(plc, tb_client, tb_labels, io_config):
    plc.set_out(0, True)
    bits = tb_client.get_inputs()["bits"]
    assert tb_labels.decode_inputs(bits)[f"PLC_{io_config.short}_OUT0"] is True
    plc.set_out(0, False)
```
**Don't skip the `profile_*` marker.** `task test:pytest`/CI filter HIL tests by it
(`pytest -m profile_<name>`, see "Test profiles" below); a new test file with no
`profile_*` mark only ever runs under `TEST_PROFILE=full`, which Task/CI never use for
BMPLC_M — it would be collected but silently never executed in CI. Pick whichever of
`profile_core`/`profile_can`/`profile_usb` matches the `RHS_TEST_*`/`RHS_SERVICE_*` flags
your `target/<name>.c` needs (see the table in "Test profiles" below for what's on in each).
For dynamic, per-pin parametrization derived from `testbench.toml` (rather than
hardcoding pin numbers), see `pytest_generate_tests` in
`user_tests/io_test/testbench/io_test.py` — `pytest.mark.parametrize` can't read
fixtures, so pin discovery there is done again, independently, at collection time.

**Running:**
```sh
# plain `pytest` with no PLC_TYPE set just collects and skips every HIL test, touching nothing
uv run pytest

# a real run against hardware
PLC_TYPE=BMPLC_M PLC_BIN=cmake-build-debug/bmplc.bin \
  uv run pytest user_tests/io_test/testbench/ -v
```
Env vars: `PLC_TYPE` (`BMPLC_M`|`BMPLC_XL`, required), `JLINK_SERIAL`/`MCU` (override
`testbench.toml`'s `[targets.*]`, needed when the toml only has a placeholder),
`PLC_BIN` (firmware to flash first; omit to test whatever's already on the
board), `TESTBENCH_CONFIG` (alternate `testbench.toml` path), `PLC_NO_POWER` (skip
the power-on/off step, e.g. if the board is already powered some other way).

### Running on-target unit tests via pytest
The device tests registered with the `runit` pass/fail framework (above) —
`user_tests/{eeprom_test,memmng_test,records_test,flash_ex_test}/`, exposed as RTT CLI
commands like `mem_test`/`eeprom_test` — are also run by
`.github/workflows/hil.yml`'s `task test:runit` step in CI. `user_tests/
unit_test/testbench/unit_test.py` is the pytest equivalent of that same CI
step, reusing the HIL harness's `plc` fixture (flash + RTT) instead of shelling out
to `bml`: it sends `?` over RTT, discovers every CLI command whose name contains
`_test`, runs each, and asserts each one's `runit_report()` line shows zero
failures. There's no `target/unit_test.c` here — the on-target test bodies already
exist in the four folders above; this file only adds the host-side discovery/run
step across all of them at once.

This requires a **Debug** build: `test()`'s CMake gate
(`thirdparty/rhs/cmake/rhs.cmake`) only compiles `*_test` commands into
`CMAKE_BUILD_TYPE=Debug` binaries, so flashing a Release build will make `?` return
zero `_test` commands — the test fails loudly in that case rather than reporting a
meaningless "0 ran, 0 failed" pass.

```sh
PLC_TYPE=BMPLC_M PLC_BIN=cmake-build-debug/bmplc.bin \
  uv run pytest user_tests/unit_test/testbench/ -v
```
Same env vars and fixtures as the HIL tests above.

### Test profiles (`TEST_PROFILE`) and the local `task` runner
Building every `user_tests/` subdirectory into one firmware at once (`TEST_PROFILE=full`,
still the default — unchanged from the behavior described above, for interactive VSCode
debugging) runs BMPLC_M's Debug build up to ~97% RAM, and BMPLC_M's bxCAN and USB share SRAM
(STM32F103, RM0008): real CAN traffic while the USB CDC-NET service is live hangs the board
dead. `toolchains/test_profile.cmake` (included from the root `CMakeLists.txt`) layers a
`TEST_PROFILE` cache variable on top of the board's own `toolchains/<board>.cmake` defaults to
split tests into separate, smaller firmware builds instead:

| | `core` | `can` | `usb` | `full` |
|---|---|---|---|---|
| BMPLC_M | eeprom/memmng/records/io/exti; CAN+USB+**CDC-NET off** | `can_hal_test` + usb_bridge's CAN-bridge tests; generic tests + **CDC-NET off** | usb_bridge (non-CAN) + usb_mount; CAN + generic tests + **CDC-NET off** | everything together, CDC-NET on (today's default; never used by Task/CI on M) |
| BMPLC_XL | generic tests only; CAN+USB off | defined, not wired into Task/CI yet | defined, not wired into Task/CI yet | everything together (used by Task/CI — no hardware conflict on XL) |
| G0B1 | generic tests only | n/a (no CAN HAL yet) | n/a | everything together (used by Task/CI) |

On BMPLC_M, `core`/`can`/`usb` all turn `RHS_SERVICE_USB_CDC_NET` off: `can` for the actual
hardware hazard above, `core`/`usb` because none of their tests touch USB networking and
leaving it on bought almost nothing. `can`/`usb` also turn the generic eeprom/memmng/records/
flash_ex/io/exti/adc test flags off (`core`'s alone) — otherwise `task test:runit`'s generic
RTT `_test` sweep (no per-profile marker filtering, see below) would re-run the exact same
eeprom/mem/records assertions on every profile for no reason. Measured on BMPLC_M Debug
builds: `full` is 97.30% RAM (TODO.md's "~97%"), `core` is 82.65%, `can` is 85.62%, `usb` is
84.19%. Turning CDC-NET off in `core` also exposed a latent bug worth knowing about:
`eeprom_test.c` calls `rhs_hal_random_get()` unconditionally, but `rhs_hal_random` was only
ever pulled in as a side effect of `RHS_SERVICE_USB_BRIDGE`/`RHS_SERVICE_USB_CDC_NET` being on
— `toolchains/test_profile.cmake`'s `core` branch now sets `RHS_HAL_RANDOM ON` explicitly to
restore it.

Which `testbench/*.py` file belongs to which profile is declared **in the test file itself**,
via a `profile_core`/`profile_can`/`profile_usb` pytest marker on its `pytestmark` (registered
in `pyproject.toml`) — not a path list maintained elsewhere. `TEST_PROFILE=full` runs pytest
with no `-m` filter (everything); `core`/`can`/`usb` run `pytest -m profile_<name>`.

Local CLI runner: [`go-task`](https://taskfile.dev) (`brew install go-task`), via the root
`Taskfile.yml` — run `task --list` for the full task list. `MCU` and the J-Link serial for
BMPLC_M/BMPLC_XL are resolved automatically (`scripts/task_resolve_{mcu,jlink_serial}.sh`,
from `testbench/testbench.toml`) — you never need to pass them for those two boards. The main
entry points:

```sh
# cmake configure+build for one (board, profile)
task build PLC_TYPE=BMPLC_M PROFILE=can

# build, then run the generic runit sweep and the profile's HIL pytest suites (pytest's own
# `plc` fixture flashes PLC_BIN itself -- no separate flash step)
task test:profile PLC_TYPE=BMPLC_M PROFILE=can

# G0B1 is a board on the desk (no testbench.toml entry) -- pass its serial explicitly
task test:profile PLC_TYPE=G0B1 PROFILE=core JLINK_SERIAL=...

# every (board, profile) combo used in CI, keeps going on failure, prints a PASS/FAIL summary
# only needs JLINK_SERIAL_G0B1 exported (M/XL are resolved automatically)
task test:matrix

# a board not on the bench right now (e.g. G0B1 not wired up yet) -- skip it with BOARDS=
task test:matrix BOARDS="BMPLC_M BMPLC_XL"

# the above, COUNT times, saved to test-matrix-results.md at the repo root (BOARDS= also works here)
task test:matrix:repeat COUNT=5
```

**Running one specific board + profile** — every valid `PLC_TYPE`/`PROFILE` pair (see the table
above for what each profile means on that board):

```sh
task test:profile PLC_TYPE=BMPLC_M  PROFILE=core
task test:profile PLC_TYPE=BMPLC_M  PROFILE=can
task test:profile PLC_TYPE=BMPLC_M  PROFILE=usb

task test:profile PLC_TYPE=BMPLC_XL PROFILE=core
task test:profile PLC_TYPE=BMPLC_XL PROFILE=full

# G0B1 is a board on the desk (no testbench.toml entry) -- pass its serial explicitly
task test:profile PLC_TYPE=G0B1     PROFILE=core JLINK_SERIAL=...
task test:profile PLC_TYPE=G0B1     PROFILE=full JLINK_SERIAL=...
```

`BMPLC_M PROFILE=full`, `BMPLC_XL PROFILE=can`/`usb` are valid `cmake`/`task build` targets too
(see `toolchains/test_profile.cmake`) but are deliberately not used by `test:profile`'s CI/Task
matrix — `full` on M still has the CAN/CDC-NET hardware hazard, and `can`/`usb` on XL exist only
as future-proofing (no board needs that split today).

`.github/workflows/hil.yml` runs `task test:profile` per matrix job on this repo's self-hosted
runner (push to `main`, or manually via the Actions tab's "Run workflow" button) — any CI job
is reproducible locally with the exact same command.
