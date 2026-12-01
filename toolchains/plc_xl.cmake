# BMPLC_XL: STM32F765ZG, Cortex-M7
# Selected by PLC_TYPE in the root CMakeLists.txt, common part is in common.cmake

################################################## Board ##################################################

set(MCU_CPU cortex-m7)
set(MCU_FPU_FLAGS -mfloat-abi=hard -mfpu=fpv4-sp-d16)
set(MCU_FAMILY f7)
set(MCU_STARTUP startup_stm32f765xx.s)
set(MCU_DEFINES
    USE_HAL_DRIVER
    USE_FULL_LL_DRIVER
    STM32F765xx
    ARM_MATH_CM7
    ARM_MATH_MATRIX_CHECK
    ARM_MATH_ROUNDING
    BMPLC_XL
)
set(LINKER_SCRIPT ${CMAKE_CURRENT_LIST_DIR}/STM32F765ZGTX_FLASH.ld)

set(DEVICE_TYPE "STM32F765ZG")
set(DEVICE_SVD_FILE "toolchains/STM32F765.svd")

include(${CMAKE_CURRENT_LIST_DIR}/common.cmake)
