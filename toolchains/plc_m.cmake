# BMPLC_M: STM32F103RE, Cortex-M3
# Selected by PLC_TYPE in the root CMakeLists.txt, common part is in common.cmake

################################################## Board ##################################################

set(MCU_CPU cortex-m3)
set(MCU_FPU_FLAGS "")
set(MCU_FAMILY f1)
set(MCU_STARTUP startup_stm32f103xe.s)
set(MCU_DEFINES
    USE_HAL_DRIVER
    USE_FULL_LL_DRIVER
    STM32F103xE
    ARM_MATH_CM3
    ARM_MATH_MATRIX_CHECK
    ARM_MATH_ROUNDING
    BMPLC_M
)
set(LINKER_SCRIPT ${CMAKE_CURRENT_LIST_DIR}/STM32F103RETX_FLASH.ld)

set(DEVICE_TYPE "STM32F103RE")
set(DEVICE_SVD_FILE "toolchains/STM32F103.svd")

include(${CMAKE_CURRENT_LIST_DIR}/common.cmake)

################################################## RHS configuration ##################################################

## HAL (also enabled by the services that need them)
set(RHS_HAL_SPEAKER OFF)
set(RHS_HAL_FLASH_EX OFF)
set(RHS_HAL_RTC OFF)
set(RHS_HAL_I2C OFF)
set(RHS_HAL_SERIAL OFF)
set(RHS_HAL_CAN OFF)
set(RHS_HAL_RANDOM OFF)
set(RHS_HAL_USB OFF)
set(RHS_HAL_ETH OFF)
set(RHS_HAL_ADC OFF)                      # only G0B1 is supported

## SystemView: off -- measured on hardware-realistic build (MinSizeRel,
## 2026-11-30): BMPLC_M's 64 KB SRAM already runs at 99.74% (168 B free,
## baseline, no SystemView). SystemView adds ~440 B even at the library's
## smallest working RTT buffer (1024 B) -- FreeRTOSV11's task-tracking
## table plus its own bookkeeping -- which overflows RAM by 272 B. A
## -O0/Debug build is not representative here (far bigger margin deficit,
## unrelated to SystemView: BMPLC_M already doesn't fit at -O0 even with
## this off). J-Link on the bench would support a live capture; RAM does
## not. Re-evaluate only if ~500 B is freed up elsewhere on this board.
set(RHS_SYSVIEW OFF)

## BSP / DRIVERS
set(RHS_DRIVER_EEPROM ON)
set(RHS_BSP_IO ON)

## SERVICES
set(RHS_SERVICE_NOTIFICATION ON)
set(RHS_SERVICE_CAN_OPEN ON)
set(RHS_SERVICE_USB_BRIDGE ON)            # USB CDC/NCM bridge to CAN, RS232, RS485, Ethernet

set(RHS_SERVICE_USB_CDC_NET ON)
set(RHS_USB_CDC_NET_IP "192.168.3.100")
set(RHS_USB_CDC_NET_GATEWAY "192.168.3.1")
set(RHS_USB_CDC_NET_NETMASK "255.255.255.0")

set(RHS_SERVICE_ETH_NET OFF)
set(RHS_ETH_NET_IP "192.168.0.100")
set(RHS_ETH_NET_GATEWAY "192.168.0.1")
set(RHS_ETH_NET_NETMASK "255.255.255.0")

## TESTS
set(RHS_TEST_EEPROM ON)
set(RHS_TEST_MEMMNG ON)
set(RHS_TEST_RECORDS ON)
set(RHS_TEST_FLASH_EX OFF)
set(RHS_TEST_IO ON)
set(RHS_TEST_EXTI ON)
set(RHS_TEST_USB_BRIDGE ON)
set(RHS_TEST_USB_BRIDGE_APP ON)
set(RHS_TEST_USB_MOUNT ON)
set(RHS_TEST_ADC OFF)
set(RHS_TEST_CAN ON)
