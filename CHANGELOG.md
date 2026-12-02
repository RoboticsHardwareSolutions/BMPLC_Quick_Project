# [Unreleased]

### Fix
- Every `hil.yml` job failed in `test:runit` with "could not find the io_hub 'testbench' daemon binary": `actions/checkout`'s `git clean` wipes `testbench/io_hub/build/` on each run, nothing in `hil.yml`/`Taskfile.yml` rebuilt it, and pytest's `io_hub_daemon` fixture (`conftest.py`) only spawns an existing binary (one per pytest session, stopped on teardown) -- it never builds one. `Taskfile.yml` gains `testbench:configure`/`testbench:build` (the daemon's host-native cmake recipe from `testbench/io_hub/README.md`, status-guarded like `configure`/`build`) and `test:runit`/`test:pytest` depend on it, so `test:profile` -- what CI runs -- rebuilds the daemon before every pytest session; `hil.yml` itself is unchanged. The first configure needs `autoconf`/`automake`/`libtool` on the host (libmodbus's `config.h`); `testbench/io_hub/build/` and its IDE build dirs are now gitignored

# [0.2.4] - 2026-12-02

### Feature
- `task build:matrix` (`Taskfile.yml`): builds every valid `(PLC_TYPE, PROFILE)` firmware -- BMPLC_M and BMPLC_XL x `full`/`core`/`can`/`usb`/`serial`/`eth`, G0B1 x `full`/`core` -- into `build/<plc_type>-<profile>` with a PASS/FAIL summary; build only, no flash or bench. 13 of the 14 link: `BMPLC_M`/`full` is 184 B over its 64 KB RAM in Debug (pre-existing, the per-profile builds exist for exactly that), `BMPLC_M`/`eth` sits at 97.6%

### Refactor
- `thirdparty/rhs` bumped to `[0.2.3]`: `rhs_hal_usb` and `rhs_hal_eth` no longer use the old `old_rhs_hal_gpio.h` macros -- D-/D+ and the nine RMII pins go through `rhs_hal_gpio` on every board (`RHSGpioAltFnOTG_FS` / `RHSGpioAltFnETH` added for the two alternate functions the new HAL lacked), the old header is deleted. Verified with the matrix above: all three boards compile without warnings and BMPLC_XL links in every profile -- see the submodule's changelog

# [0.2.3] - 2026-12-01

### Feature
- `usb_bridge`'s Eth target now has full HIL coverage, mirroring what CAN and serial already had: `user_tests/usb_bridge_test/testbench/test_usb_bridge_eth_app.py` (App-mode echo round-trips 46/500/1500 B, state counters, queued burst path, App-mode device-send rejection, singleton refusal, eth -> rs232 target switching), `_app_ip.py` (the `usb_bridge_echo eth ip` mongoose DHCP server: a real lease on the host, ping, heap across start/stop cycles), `_both.py` (Both/BridgeApp routing both directions with content-distinguishable echo, counters seeing both sides, app->device send reaching the wire, 50-frame burst routing with no loss/duplication, Both -> rs232 switching), `_bridge.py` (production `usb eth bridge` pass-through both directions, device counters with a live link) and `_eth_stress.py` (throughput characterization: measured ceiling ~500 frames/s per direction ≈ 6 Mbit/s at 1500 B, UDP/iperf3-shaped traffic matching raw-frame figures, wire-speed burst behaviour against the 8 KB receive queue documented, sustained bidirectional load)
- `usb_bridge_echo` grew the Eth targets to drive all that: `eth` (raw-frame echo with swapped MACs), `eth ip` (mongoose DHCP server over the App-mode data API -- host tests get a real IPv4 via plain DHCP, no sudo/scapy needed for the IP-level tests), `eth both`, `burst <n> [device]` (queue-path bursts aimed at either port) and a `link:` field in `state`
- `TEST_PROFILE=eth` (`toolchains/test_profile.cmake`): the Eth suites in their own firmware per board, same isolation pattern as `can`/`usb`/`serial`; wired into `Taskfile.yml` (the generic runit sweep is skipped for this profile -- its coverage is entirely the `profile_eth` pytest suites) and `hil.yml` (`BMPLC_M`/`eth` matrix job)
- HIL stand: `[iface.eth]` bench Ethernet port (`testbench/testbench.toml`) -- a fixed link to BMPLC_XL's RJ45, direct cable or through a switch (the USB-originated tests address the bench NIC's MAC specifically so a switch forwards them correctly); `scapy` added to the harness dependencies
- `usb_bridge_hw.py`: Eth helpers (interface discovery by firmware MAC with scapy cache reload, `_wait_eth_link_up()` polling the firmware's real PHY link state instead of guessing a settle delay, DHCP lease wait that rejects APIPA self-assignment)
- `thirdparty/rhs` bumped to `[0.2.2]`: Eth App mode on boards without a MAC (BMPLC_M), `usb_bridge_eth_link_up()`, `UsbBridgeOpenCallback` -- see the submodule's changelog

### Fix
- `thirdparty/rhs` `[0.2.2]`'s batch of real-hardware Eth fixes, every one found by the new suites on the bench: `rhs_hal_eth_init()` never clocking SYSCFG before the RMII select (MAC stuck in MII mode, `eth_start()` hung forever on a cold boot); `eth_stop()`/`eth_net_stop()` freeing mongoose's receive queue while the promiscuous MAC's IRQ was still delivering bench broadcast frames into it (heap corruption, delayed HardFault on the next target start -- 100% reproducible on eth -> rs232 switching); a `tusb_deinit()`-less teardown leaving the host to a 30-90 s "device stopped responding" timeout instead of a ~1.2 s disconnect; the bridge worker parked in a blocking `tud_task()` so application->device frames sat in the app queue whenever the USB link went quiet
- `test_usb_bridge_can_bridge_hal_load.py`'s wire-rate generator firmware (`build/bmplc_m-can/bmplc.bin`) missing in CI: present locally only as a `task test:matrix` leftover, but `hil.yml` runs each `(PLC_TYPE, PROFILE)` as its own isolated job/checkout. `Taskfile.yml`'s `test:profile` now builds it itself when `PLC_TYPE=BMPLC_XL PROFILE=full`
- `hil.yml` could run its whole matrix twice back to back (or race itself for the J-Links) for one commit: a release tag and the branch it's merged into both point at the same SHA, and each push is its own event. Added a `concurrency` group keyed on `github.sha` with `cancel-in-progress: true`
- Bench `[iface.rs232]` adapter swapped (FT232R -> Prolific PL2303 clone): `usb_location` updated in `testbench.toml`, adapter table updated in `testbench/io_hub/README.md`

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
