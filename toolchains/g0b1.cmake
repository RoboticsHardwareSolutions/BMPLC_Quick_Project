# G0B1: STM32G0B1KC, Cortex-M0+
# Selected by PLC_TYPE in the root CMakeLists.txt, common part is in common.cmake

################################################## Board ##################################################

set(MCU_CPU cortex-m0plus)
set(MCU_FPU_FLAGS "")
set(MCU_FAMILY g0)
set(MCU_STARTUP startup_stm32g0b1xx.s)
set(MCU_DEFINES
    USE_HAL_DRIVER
    USE_FULL_LL_DRIVER
    STM32G0B1xx
)
set(LINKER_SCRIPT ${CMAKE_CURRENT_LIST_DIR}/STM32G0B1KCUX_FLASH.ld)

set(DEVICE_TYPE "STM32G0B1KC")
set(DEVICE_SVD_FILE "toolchains/STM32G0B1.svd")

include(${CMAKE_CURRENT_LIST_DIR}/common.cmake)
