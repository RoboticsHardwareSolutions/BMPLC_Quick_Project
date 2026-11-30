# [Unreleased]

### Fix
- `task test:profile PLC_TYPE=BMPLC_XL PROFILE=full` failed in CI (passed locally) because `test_usb_bridge_can_bridge_hal_load.py` needs a second board's firmware, `build/bmplc_m-can/bmplc.bin`, as its wire-rate generator -- present locally only as a leftover from `task test:matrix` building `BMPLC_M`/`can` earlier in the same working tree, but CI runs each `(PLC_TYPE, PROFILE)` as its own isolated job/checkout (`hil.yml`) where that artifact never existed. `Taskfile.yml`'s `test:profile` now builds it itself when `PLC_TYPE=BMPLC_XL PROFILE=full`
- `hil.yml` could run its whole matrix twice back to back (or race itself for the J-Links) for one commit: a release tag and the branch it's merged into both point at the same SHA, and each push is its own event. Added a `concurrency` group keyed on `github.sha` with `cancel-in-progress: true` so the second trigger for identical content cancels the first instead of re-running the bench

# [0.2.2] - 2026-11-30

### Feature
- `usb_bridge`'s serial targets (RS232/RS485/RS422) now have full HIL coverage for Bridge and Both/BridgeApp modes, not just App: `user_tests/usb_bridge_test/testbench/test_usb_bridge_serial_bridge.py`/`_both.py` (passthrough/echo routing, half-duplex-aware bidirectional burst), `_baud_matrix.py` (every combination of baud rate x mode x channel, plus a through-the-bridge mid-session baud switch), `_stress.py` (64 KiB+ bidirectional CRC32-verified throughput and RX drop-counter overflow/recovery); `usb_bridge_echo` test harness extended with `<target> both` for serial targets to drive the Both-mode cases
- `UsbBridgeTargetRs422` (submodule `thirdparty/rhs`, see its `CHANGELOG.md`'s `[0.2.1]`): RS422 is now a full `usb_bridge` target on BMPLC_M, same as RS232/RS485, instead of being absent from the service entirely
- `RHS_HAL_SERIAL` enabled for BMPLC_M's `TEST_PROFILE=usb` (`toolchains/test_profile.cmake`) -- without it the new Bridge/Both serial tests above could not run on this profile at all (only App mode would start); measured RAM/FLASH budget after enabling it documented inline (88.75%/36.78%, comfortable headroom)

### Fix
- `thirdparty/rhs` bumped to `[0.2.1]`: an NVIC priority tie on BMPLC_M let a sustained USB OUT stream starve UART RX almost completely (device->USB bytes silently dropped under load), and RS485's DE-pin turnaround could forward a spurious framed byte to the host as real data -- both found via this round's wider HIL coverage, not by static review; full detail in the submodule's own changelog entry
- `usb_bridge_hw.py`'s `bridge_start()` generalized to take an explicit `target` argument (was hardcoded to `"can"`); all existing CAN bridge test call sites updated accordingly
- `test_usb_bridge_cli.py`: added the RS422-unsupported expectations for G0B1 and BMPLC_XL, matching the new target's actual board restrictions

# [0.2.1] - 2026-11-30

### Feature
- HIL test suite for `rhs_hal_serial` (RS232/RS485/RS422) on BMPLC_M and BMPLC_XL (`user_tests/serial_hal_test`, `TEST_PROFILE=serial`): byte-mode and DMA TX/RX round-trip, multiple baud rates and live baud switching mid-session, non-default framing, DMA ring-buffer wraparound and sustained multi-KB volume (CRC32-verified), RX event counters, byte-mode RX queue overflow, two DMA channels running concurrently, `deinit()` racing an in-flight DMA TX
- `BMPLC_XL`'s `TEST_PROFILE=full` now also builds `serial_hal_test` (`RHS_TEST_SERIAL` added to `toolchains/plc_xl.cmake`'s own baseline -- fits comfortably, ~20% RAM/~27% FLASH alongside everything else `full` already builds there); `.github/workflows/hil.yml`'s separate `BMPLC_XL`/`serial` matrix job removed as redundant. `BMPLC_M`/`serial` stays its own job -- can't be folded into `full` there, see `toolchains/test_profile.cmake`'s `serial` profile comment
- One USB bridge `usb_bridge` (`RHS_SERVICE_USB_BRIDGE`) to CAN (SLCAN), RS232, RS485 and Ethernet with Bridge / App / Bridge+App modes, replaces the USB serial and USB-Ethernet bridges; CAN on G0B1 (FDCAN1); tests in `user_tests/usb_bridge_test` (`RHS_TEST_USB_BRIDGE`, `RHS_TEST_USB_BRIDGE_APP`)
- USB mount callback of `rhs_hal_usb` (`rhs_hal_usb_add_mount_callback()`), tests in `user_tests/usb_mount_test` (`RHS_TEST_USB_MOUNT`): unit tests on target, bridge start / stop and, on the HIL stand, a pulled cable
- ADC HAL `rhs_hal_adc` (`RHS_HAL_ADC`) for G0B1: blocking single channel reads, VDDA reference measured with VREFINT, oversampling; tests in `user_tests/adc_test` (`RHS_TEST_ADC`) on the internal channels
- Web frontend: IO panel, USB bridge control panel (hidden by default), language switcher
- HIL test suite for `rhs_hal_can` on BMPLC_M and BMPLC_XL (`user_tests/can_hal_test`), plus `can_timing_test`; CAN Bridge HIL coverage for `usb_bridge` on BMPLC_XL (frame matrix, bitrate sweep, throughput/latency stress)
- `eeprom` speed test; `\r\n` line endings in the CLI
- `pytest`/`uv`-based HIL test harness (`conftest.py`, `testbench/pyhil/`) replacing the old ad hoc Python driver, with a single `plc` fixture covering both the HIL stand and a board on the desk
- Test firmware profiles (`TEST_PROFILE=core|can|usb`, `toolchains/test_profile.cmake`) splitting `user_tests` into separate builds per board instead of one with everything: fixes BMPLC_M's ~97% RAM in Debug and the CAN HAL / USB CDC-NET SRAM hazard on STM32F103; `pytest` profile membership declared via `profile_core`/`profile_can`/`profile_usb` markers
- Local `task` CLI (`Taskfile.yml`, go-task) and a self-hosted `.github/workflows/hil.yml` running the same build/flash/test tasks per (board, profile), replacing `unit_tests.yml`
- HIL throughput/robustness coverage for `usb_bridge`'s CAN Bridge decoupled from host/`python-can` pacing: a second board (BMPLC_M) as a wire-rate CAN generator via a new `can_hal txflood` RTT command (`user_tests/can_hal_test`), plus a frame-shape matrix (DLC/extended ID/RTR), concurrent bidirectional load, and SLCAN `F` status (`DATA_OVERRUN`/`BUS_ERROR`) + post-error recovery coverage through the bridge itself (`user_tests/usb_bridge_test/testbench/test_usb_bridge_can_bridge_hal_load.py`)

### Fix
- `rhs_hal_serial` (submodule `thirdparty/rhs`): real DMA TX/RX for RS232/RS422/RS485, a DMA RX ring-buffer read-index bug that silently stopped receiving after one lap with nothing draining it, a DMA TX stream that only ever completed once per `_async_tx_dma_configure()` (every transfer after the first silently timed out), and RS485's DE pin left undriven after `rhs_hal_serial_init()` on BMPLC_M -- full list in `thirdparty/rhs/CHANGELOG.md`'s `[0.2.0]`
- `thirdparty/rserial` submodule dropped entirely (`rhs_hal_serial` no longer depends on it; nothing else in the build did either)
- G0B1 hardfault caused by flash PREFETCH
- CAN bus-off recovery
- BMPLC_M `usb can app` crashing on boot (FreeRTOS heap exhaustion, +2048B)
- Web frontend failing to build on G0B1 (no discrete I/O: `/api/io` and the I/O panel are now gated on `RHS_BSP_IO`/`/api/info`)
- `slcan_test`'s `test_bitrate` expecting S7 = 800000 bps; corrected to 750000 to match `python-can`'s own `slcan` interface mapping and this firmware's actual bitrate table
- `usb_bridge`'s SLCAN `F` status `DATA_OVERRUN` flag relatching on every RX event forever after the first dropped frame (compared `device_rx_drops` against `!= 0` instead of the last-seen value)
- `bmlab_toolkit.JLinkProgrammer` popping a native "select emulator" dialog, and segfaulting, when two J-Links are attached at once (`testbench/pyhil/jlink.py`'s `avoid_multi_emulator_prompt()`)

### Refactor
- Unified services layout and option names: `RHS_APPLICATION_*` -> `RHS_SERVICE_*`, `RHS_CDC_NET_*` -> `RHS_USB_CDC_NET_*`
- `toolchains/common.cmake`: compiler/build-type/MCU flags and RHS configuration shared by all boards instead of duplicated per board file
- Removed BMPLC_L support entirely (toolchain, `main.c`/`FreeRTOSConfig.h` guards, docs)
- Testbench rewritten as a standalone C daemon (`testbench/src/`) with IOKit-based USB port resolution, exposing state over HTTP and NNG IPC instead of fighting pytest for the serial port
- Removed `rcan` from the build in favor of `rhs_hal_can`'s own timing code

# [0.1.4] - 2026-09-01
- Supported USB OTG FS on STM32F7xx series microcontrollers with dual CDC and NCM functionality

# [0.1.3] - 2026-06-23
- Added support for STM32G0B1xx series microcontrollers in the I2C HAL driver

# [0.1.2] - 2025-09-20

### Refactor
- Migrated from LWIP to Mongoose network stack for ethernet functionality
  - Removed LWIP submodule and dependencies
  - Added Mongoose library integration for STM32F7 ethernet driver
  - Updated device templates to use `RHS_SERVICE_ETH_NET` instead of `RHS_SERVICE_LWIP`
  - Added Mongoose configuration file for STM32F7 platform

### Update
- Updated RHS subproject to latest version (commit 2c1c5f8)
- Removed unused `RHS_HAL_NETWORK` and `RHS_CAN_OPEN` flags from device templates
- Cleaned up CMakeLists.txt to conditionally build Mongoose based on service requirements

# [0.1.1] - 2025-09-09

### Feature
- Added TinyUSB library integration
- Implemented dual CDC (Communication Device Class) functionality
- Added RNDIS (Remote Network Driver Interface Specification) support

### Refactor
- Removed libusb_stm32 submodule and replaced with TinyUSB
- Refactored USB configuration and HAL settings
- Reorganized CMakeLists.txt structure for better USB library management
- Updated service settings for USB serial bridge
- Simplified device template configurations by removing conditional compilation flags
- Added RHS_TEST_RECORDS test to all device templates

### Update
- Updated rhs subproject to latest version
- Updated rcan, mongoose subproject commits
- Added USB string descriptor indices configuration

# [0.1.0] 

### Feature
- Fix launch.json for all BMPLCs
- Added run time and stack control for threads in FreeRTOSConfig.h
- Added CHANGELOG.md
