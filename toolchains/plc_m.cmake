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
