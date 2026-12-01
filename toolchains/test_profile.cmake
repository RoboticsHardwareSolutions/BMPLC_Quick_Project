# Overlay applied on top of a board toolchain's RHS_* defaults (toolchains/plc_m.cmake /
# plc_xl.cmake / g0b1.cmake), selecting one of a small number of test *profiles* -- separate
# firmware builds for user_tests/, each built into its own CMAKE_BINARY_DIR by Taskfile.yml and
# .github/workflows/hil.yml. Exists because building every user_tests/ subdirectory into one
# firmware at once (the historical default, still TEST_PROFILE=full) pushes BMPLC_M's
# debug-build RAM to ~97%, and because real CAN HAL traffic and BMPLC_M's USB CDC-NET service
# share SRAM on STM32F103 (RM0008) and must never both be live in the same firmware -- see
# TODO.md and user_tests/can_hal_test/testbench/test_can_hal.py's module docstring.
#
# TEST_PROFILE=full (default / unset): byte-identical to today's toolchains/*.cmake output --
# no RHS_TEST_*/RHS_SERVICE_*/RHS_HAL_* flag is touched below. Keeps manual/VSCode interactive
# debugging (CMakeLists.txt's generated .vscode/settings.json) unchanged, and is also the
# profile Taskfile.yml/hil.yml use for BMPLC_XL/G0B1's "everything together" CI job -- those
# boards have no documented hardware conflict forcing a split.
#
# TEST_PROFILE=core: the generic, non-CAN/non-USB-bridge tests -- eeprom/memmng/records/
#   flash_ex/io/exti/adc, unchanged from the board's own baseline. CAN and USB bridge/mount
#   test+service flags forced OFF. Used for all three boards.
# TEST_PROFILE=can: rhs_hal_can exercised directly (can_hal_test) plus usb_bridge's CAN-target
#   test files (test_usb_bridge_can_app/_can_both/_can_bridge*) -- bridging CAN *is* the
#   CAN-related feature under test, so it stays in the same firmware. RHS_SERVICE_USB_CDC_NET
#   forced OFF on BMPLC_M specifically: the actual hardware hazard is CDC-NET + real CAN
#   traffic, confirmed to hang the board dead -- USB_BRIDGE coexisting with CAN HAL is fine.
#   usb_mount_test OFF. eeprom/memmng/records/flash_ex/io/exti/adc also forced OFF -- they
#   already run under `core`; leaving them on here would just make test:runit's generic RTT
#   `_test` sweep (testbench/pyhil/unit_tests.py's `?`-discovery, no per-profile marker) run the
#   exact same eeprom/mem/records assertions again on every profile for no reason. Only wired
#   into Taskfile.yml/hil.yml for BMPLC_M; defined for BMPLC_XL too (no hardware need today, but
#   cheap to keep ready if that ever changes).
# TEST_PROFILE=usb: usb_bridge's non-CAN test files (_cli, _serial_app, _serial_bridge,
#   _serial_both, _serial_baud_matrix, _serial_stress) plus usb_mount_test. CAN HAL / CAN_OPEN
#   test+service forced OFF, and the same generic eeprom/memmng/records/flash_ex/io/exti/adc
#   tests as above forced OFF for the same reason (core-only, no re-running them here). Same
#   story as `can`: only wired into Taskfile.yml/hil.yml for BMPLC_M today; defined for
#   BMPLC_XL as a future-proofing no-op.
#   RHS_HAL_SERIAL is turned ON for BMPLC_M here (OFF by default in toolchains/plc_m.cmake) --
#   without it usb_bridge_serial.c's serial_unsupported() rejects every mode but App for
#   rs232/rs485/rs422, so the Bridge/Both serial test files above cannot run on this board at
#   all under this profile. No documented hardware conflict between RHS_HAL_SERIAL and
#   RHS_SERVICE_USB_BRIDGE/CDC (unlike the CAN+CDC-NET SRAM conflict in the `can` branch below)
#   -- measured on BMPLC_M Debug build after turning it on: 88.75% RAM (up from the 84.19%
#   quoted above for this profile before RS422 + RHS_HAL_SERIAL), 36.78% FLASH. Comfortable
#   headroom on both.
#
# G0B1 has no CAN HAL at all today (no RHS_TEST_CAN in toolchains/g0b1.cmake -- FDCAN support is
# future work per TODO.md): TEST_PROFILE=can/usb are not meaningful for it and are not defined
# below; Taskfile.yml / hil.yml only ever use `core` and `full` for G0B1.

# TEST_PROFILE=serial: rhs_hal_serial exercised directly (serial_hal_test), by analogy with
#   the `can` profile above. RHS_HAL_SERIAL is OFF by default on BMPLC_M (toolchains/plc_m.cmake)
#   -- the module has never been part of a real BMPLC_M firmware image before this profile --
#   so this profile's whole purpose on that board is turning it ON. No documented hardware
#   conflict with CAN/USB on either board (unlike CAN+CDC-NET on M), so nothing else is forced
#   off besides the usual core-only generic tests. Not meaningfully different from `full` on
#   BMPLC_XL: RHS_TEST_SERIAL/RHS_HAL_SERIAL are both already ON in plc_xl.cmake's own baseline
#   (confirmed to fit comfortably: ~20% RAM, ~32% FLASH alongside everything else `full`
#   already builds there) -- this profile exists mainly for BMPLC_M, where `full` can't safely
#   carry it (CAN_OPEN + real CAN traffic + CDC-NET's SRAM conflict, see the `can` branch
#   above, makes one "everything together" firmware impossible on that board at all).

# TEST_PROFILE=eth: usb_bridge's Eth target (usb_bridge_eth.c) in its own firmware, isolated from
#   `full` the same way `can`/`usb`/`serial` are. CAN off everywhere -- not needed, and keeps the
#   board clear of the CAN+CDC-NET SRAM hazard (see `can` branch above) since, unlike `can`/`usb`/
#   `serial`, this profile deliberately does NOT force RHS_SERVICE_USB_CDC_NET off: that service is
#   exactly where usb_bridge_eth.c's NCM descriptor (usb_cdc_enet_desc) and TinyUSB NCM sources come
#   from (see usb_bridge_eth.c's top comment and thirdparty/CMakeLists.txt), and it is the only one
#   of the two prerequisites (RHS_HAL_ETH / RHS_SERVICE_USB_CDC_NET) BMPLC_M has at all -- BMPLC_M has
#   no Ethernet MAC, so `usb eth ...` there only ever reaches App mode (eth_unsupported() rejects
#   Bridge/BridgeApp without RHS_HAL_ETH). Left untouched (board default) on both boards:
#   RHS_SERVICE_USB_CDC_NET (ON on both already) and RHS_HAL_ETH (OFF on M, ON on XL) -- XL therefore
#   gets Bridge/App/BridgeApp all three here, same as it already does under `full`; the point of a
#   separate profile on XL is only to drop CAN_OPEN/CAN HAL's RAM/flash cost and the core-only tests
#   out of the way for HIL runs that target Eth specifically. RHS_TEST_USB_BRIDGE_APP ON -- the
#   App-mode echo target (user_tests/usb_bridge_test/target/usb_bridge_echo.c) now has an Eth-frame
#   echo callback (echo_on_eth), used by test_usb_bridge_eth_app.py/_both.py. Only wired into
#   Taskfile.yml/hil.yml for BMPLC_M today; defined for BMPLC_XL too, same future-proofing-no-op
#   reasoning as `can`/`usb` above.
#
# G0B1 has neither prerequisite (no RHS_HAL_ETH, RHS_SERVICE_USB_CDC_NET OFF in toolchains/g0b1.cmake)
# -- TEST_PROFILE=eth is not defined for it, same as can/usb/serial above.

set(TEST_PROFILE "full" CACHE STRING
    "Test firmware profile: full (default, today's exact per-board behavior) | core | can | usb | serial | eth")
set_property(CACHE TEST_PROFILE PROPERTY STRINGS full core can usb serial eth)

if(NOT TEST_PROFILE STREQUAL "full")
    if(NOT (PLC_TYPE STREQUAL "BMPLC_M" OR PLC_TYPE STREQUAL "BMPLC_XL" OR PLC_TYPE STREQUAL "G0B1"))
        message(FATAL_ERROR "TEST_PROFILE=${TEST_PROFILE} needs a known PLC_TYPE, got '${PLC_TYPE}'")
    endif()

    if(TEST_PROFILE STREQUAL "core")
        # --- CAN off everywhere ---
        set(RHS_TEST_CAN OFF)
        set(RHS_SERVICE_CAN_OPEN OFF)
        set(RHS_HAL_CAN OFF)
        # --- USB bridge/mount off everywhere ---
        set(RHS_TEST_USB_BRIDGE OFF)
        set(RHS_TEST_USB_BRIDGE_APP OFF)
        set(RHS_TEST_USB_MOUNT OFF)
        set(RHS_SERVICE_USB_BRIDGE OFF)
        # None of this profile's tests (eeprom/memmng/records/flash_ex/io/exti/adc) touch USB
        # networking -- turning CDC-NET off too is pure RAM/flash headroom. Measured on BMPLC_M
        # Debug builds: TEST_PROFILE=full is 97.30% RAM (TODO.md's "~97%"); core (this profile)
        # is 82.65%; can is 85.62%; usb is 84.19% (each profile's generic eeprom/memmng/records
        # tests also moved to core-only, see the "can"/"usb" branches below).
        set(RHS_SERVICE_USB_CDC_NET OFF)
        # eeprom_test.c calls rhs_hal_random_get() unconditionally, but thirdparty/rhs/hal's
        # rhs_hal_random target (and the declaration it exposes) is otherwise only pulled in by
        # `RHS_HAL_RANDOM OR RHS_HAL_USB OR RHS_SERVICE_USB_BRIDGE OR RHS_SERVICE_USB_CDC_NET OR
        # RHS_HAL_I2C` -- on the board's own baseline that's always true because USB_BRIDGE/
        # CDC-NET are always on, so this coupling never surfaced before core turned both off.
        set(RHS_HAL_RANDOM ON)

    elseif(TEST_PROFILE STREQUAL "can")
        if(PLC_TYPE STREQUAL "G0B1")
            message(FATAL_ERROR "TEST_PROFILE=can is not meaningful on G0B1: no CAN HAL yet (see TODO.md)")
        endif()

        set(RHS_TEST_USB_MOUNT OFF)          # universal across boards for this profile
        set(RHS_TEST_USB_BRIDGE OFF)         # slcan_test is not CAN-specific -- lives in "usb"
        # core-only tests (no RHS_HAL_RANDOM dependency here -- none of these call it):
        set(RHS_TEST_EEPROM OFF)
        set(RHS_TEST_MEMMNG OFF)
        set(RHS_TEST_RECORDS OFF)
        set(RHS_TEST_FLASH_EX OFF)
        set(RHS_TEST_IO OFF)
        set(RHS_TEST_EXTI OFF)
        set(RHS_TEST_ADC OFF)

        if(PLC_TYPE STREQUAL "BMPLC_M")
            set(RHS_TEST_CAN ON)
            set(RHS_SERVICE_CAN_OPEN ON)     # exposes rhs_hal_can on M; RHS_HAL_CAN itself stays
                                              # OFF, as in plc_m.cmake -- the OR in
                                              # thirdparty/rhs/hal/CMakeLists.txt still builds it
            set(RHS_SERVICE_USB_BRIDGE ON)   # usb_bridge CAN-target test files need this
            set(RHS_TEST_USB_BRIDGE_APP ON)  # usb_bridge_echo.c, used by can_app/can_both tests
            set(RHS_SERVICE_USB_CDC_NET OFF) # *** the hardware-hazard fix: no CDC-NET while
                                              #     touching real CAN traffic on M ***
        elseif(PLC_TYPE STREQUAL "BMPLC_XL")
            set(RHS_TEST_CAN ON)
            set(RHS_HAL_CAN ON)              # already ON in plc_xl.cmake; explicit for clarity
            set(RHS_SERVICE_USB_BRIDGE ON)
            set(RHS_TEST_USB_BRIDGE_APP ON)
            # RHS_SERVICE_USB_CDC_NET: no documented SRAM conflict on F765 -- left at
            # plc_xl.cmake's own default (ON).
        endif()

    elseif(TEST_PROFILE STREQUAL "usb")
        if(PLC_TYPE STREQUAL "G0B1")
            message(FATAL_ERROR "TEST_PROFILE=usb is not wired up for G0B1 -- use core or full")
        endif()

        set(RHS_TEST_CAN OFF)
        set(RHS_SERVICE_CAN_OPEN OFF)
        set(RHS_HAL_CAN OFF)
        # core-only tests -- see the "can" branch above for why these are off here too:
        set(RHS_TEST_EEPROM OFF)
        set(RHS_TEST_MEMMNG OFF)
        set(RHS_TEST_RECORDS OFF)
        set(RHS_TEST_FLASH_EX OFF)
        set(RHS_TEST_IO OFF)
        set(RHS_TEST_EXTI OFF)
        set(RHS_TEST_ADC OFF)
        set(RHS_SERVICE_USB_BRIDGE ON)
        # usb_bridge_test/usb_mount_test exercise the CDC-ACM bridge and mass-storage USB
        # functions, not USB-over-CDC networking -- CDC-NET off is pure RAM/flash headroom,
        # same reasoning as the "core" profile above.
        set(RHS_SERVICE_USB_CDC_NET OFF)
        set(RHS_TEST_USB_BRIDGE ON)
        set(RHS_TEST_USB_BRIDGE_APP ON)
        set(RHS_TEST_USB_MOUNT ON)
        if(PLC_TYPE STREQUAL "BMPLC_M")
            set(RHS_HAL_SERIAL ON)  # see the TEST_PROFILE=usb comment block above
        endif()

    elseif(TEST_PROFILE STREQUAL "serial")
        if(PLC_TYPE STREQUAL "G0B1")
            message(FATAL_ERROR "TEST_PROFILE=serial is not meaningful on G0B1: no rhs_hal_serial today")
        endif()

        # core-only tests -- see the "can" branch above for why these are off here too:
        set(RHS_TEST_EEPROM OFF)
        set(RHS_TEST_MEMMNG OFF)
        set(RHS_TEST_RECORDS OFF)
        set(RHS_TEST_FLASH_EX OFF)
        set(RHS_TEST_IO OFF)
        set(RHS_TEST_EXTI OFF)
        set(RHS_TEST_ADC OFF)
        set(RHS_TEST_USB_MOUNT OFF)
        set(RHS_TEST_USB_BRIDGE OFF)
        set(RHS_TEST_USB_BRIDGE_APP OFF)
        set(RHS_SERVICE_USB_BRIDGE OFF)   # not needed: serial_hal_test talks to rhs_hal_serial
                                           # directly, not through usb_bridge_serial.c
        set(RHS_SERVICE_USB_CDC_NET OFF)  # RAM headroom, same reasoning as the "can"/"usb"
                                           # profiles above -- BMPLC_M Debug RAM is tight enough
                                           # (~97% on `full`) that this profile overflows RAM
                                           # without it even with USB_BRIDGE also off

        set(RHS_TEST_SERIAL ON)
        set(RHS_HAL_SERIAL ON)  # OFF by default on BMPLC_M (plc_m.cmake); already ON on BMPLC_XL

    elseif(TEST_PROFILE STREQUAL "eth")
        if(PLC_TYPE STREQUAL "G0B1")
            message(FATAL_ERROR "TEST_PROFILE=eth is not meaningful on G0B1: no Ethernet MAC and no USB CDC-NET (see TODO.md)")
        endif()

        set(RHS_TEST_CAN OFF)
        set(RHS_SERVICE_CAN_OPEN OFF)
        set(RHS_HAL_CAN OFF)
        # core-only tests -- see the "can" branch above for why these are off here too:
        set(RHS_TEST_EEPROM OFF)
        set(RHS_TEST_MEMMNG OFF)
        set(RHS_TEST_RECORDS OFF)
        set(RHS_TEST_FLASH_EX OFF)
        set(RHS_TEST_IO OFF)
        set(RHS_TEST_EXTI OFF)
        set(RHS_TEST_ADC OFF)
        set(RHS_TEST_USB_MOUNT OFF)
        set(RHS_TEST_USB_BRIDGE OFF)  # slcan_test is CAN-specific, not needed here

        set(RHS_SERVICE_USB_BRIDGE ON)
        set(RHS_TEST_USB_BRIDGE_APP ON)  # usb_bridge_echo.c's echo_on_eth, used by App/Both Eth tests
        # RHS_SERVICE_USB_CDC_NET / RHS_HAL_ETH: deliberately left at the board's own default --
        # see the profile doc comment above for why (M only has the former, XL has both).

    else()
        message(FATAL_ERROR "Unknown TEST_PROFILE=${TEST_PROFILE}: must be full, core, can, usb, serial or eth")
    endif()
endif()
