# Common part of the board toolchains: arm-none-eabi compiler, build types, MCU flags, sources,
# linker script and the RHS_* feature-flag matrix. Not a toolchain on its own: a board file sets
# the variables below and then includes this file.
#
#   MCU_CPU        -mcpu value: cortex-m0plus / cortex-m3 / cortex-m7
#   MCU_FPU_FLAGS  float ABI flags for compiler and linker, empty for soft float
#   MCU_FAMILY     STM32 family suffix: core/inc/<family>, core/src/<family>, thirdparty/stm32<family>_hal, ..._cmsis
#   MCU_STARTUP    startup file in thirdparty/stm32<family>_cmsis/Source/Templates/gcc
#   MCU_DEFINES    MCU, HAL and board compile definitions
#   LINKER_SCRIPT  path to the .ld file
#
# Provides SOURCES (MCU startup, HAL and core/ files) and LINKER_SCRIPT for add_executable().

foreach(required MCU_CPU MCU_FAMILY MCU_STARTUP MCU_DEFINES LINKER_SCRIPT)
    if(NOT DEFINED ${required})
        message(FATAL_ERROR "${required} must be set before include(common.cmake)")
    endif()
endforeach()

########################################## Compiler ##########################################

set(CMAKE_SYSTEM_NAME Generic)
set(CMAKE_C_COMPILER arm-none-eabi-gcc)
set(CMAKE_CXX_COMPILER arm-none-eabi-g++)
set(CMAKE_ASM_COMPILER arm-none-eabi-gcc)
set(CMAKE_AR arm-none-eabi-ar)
set(CMAKE_OBJCOPY arm-none-eabi-objcopy)
set(CMAKE_OBJDUMP arm-none-eabi-objdump)
set(SIZE arm-none-eabi-size)
set(CMAKE_TRY_COMPILE_TARGET_TYPE STATIC_LIBRARY)

set(CMAKE_EXECUTABLE_SUFFIX_C .elf)

########################################## Build type ########################################

if("${CMAKE_BUILD_TYPE}" STREQUAL "Release")
    message(STATUS "Maximum optimization for speed")
    add_compile_options(-Ofast)
elseif("${CMAKE_BUILD_TYPE}" STREQUAL "RelWithDebInfo")
    message(STATUS "Maximum optimization for speed, debug info included")
    add_compile_options(-Ofast -g)
elseif("${CMAKE_BUILD_TYPE}" STREQUAL "MinSizeRel")
    message(STATUS "Maximum optimization for size")
    add_compile_options(-g -Os)
elseif("${CMAKE_BUILD_TYPE}" STREQUAL "MinOptDebInfo")
    message(STATUS "Optimization for debugging")
    add_compile_options(-Og -g)
else()
    message(STATUS "No optimization")
    add_compile_options(-g)
endif()

########################################## MCU ###############################################

# -mcpu must stay in the directory compile options: thirdparty/CMakeLists.txt reads it to choose the FreeRTOS port
add_compile_options(${MCU_FPU_FLAGS} -mcpu=${MCU_CPU} -mthumb)
add_compile_options(-ffunction-sections -fdata-sections -fno-common -fmessage-length=0)
add_link_options(${MCU_FPU_FLAGS} -mcpu=${MCU_CPU} -mthumb)

add_compile_definitions(${MCU_DEFINES})

include_directories(
    core/inc
    core/inc/${MCU_FAMILY}
    thirdparty/stm32${MCU_FAMILY}_hal/Inc
    thirdparty/stm32${MCU_FAMILY}_hal/Inc/Legacy
    thirdparty/stm32${MCU_FAMILY}_cmsis/Include
    thirdparty/cmsis/CMSIS/Core/Include
)

file(GLOB_RECURSE SOURCES
    "core/src/syscalls.c"
    "core/src/sysmem.c"
    "core/src/${MCU_FAMILY}/*.*"
    "thirdparty/stm32${MCU_FAMILY}_hal/*.*"
    "thirdparty/stm32${MCU_FAMILY}_cmsis/Source/Templates/gcc/${MCU_STARTUP}"
)
list(FILTER SOURCES EXCLUDE REGEX "_template[.]c$")

########################################## Linker ############################################

add_link_options(-Wl,-gc-sections,--print-memory-usage,-Map=${PROJECT_BINARY_DIR}/${PROJECT_NAME}.map)
add_link_options(-T ${LINKER_SCRIPT})

########################################## RHS configuration ##################################

# Shared RHS_* feature-flag matrix for all boards. Each _row() call below is one row of a
# table: the flag name, then its value for BMPLC_M, BMPLC_XL and G0B1, in that column order.
# Read a row straight across to compare boards; read a column straight down to see one board's
# full config. PLC_TYPE picks the column.
#
# Where the original per-board files left a variable unset (RHS_TEST_CAN on G0B1,
# RHS_TEST_SERIAL on BMPLC_M/G0B1), the row below sets it to OFF instead: every downstream
# if(RHS_TEST_*) check treats "unset" and "OFF" identically, so behavior is unchanged.

# _row(name val_m val_xl val_g0b1) sets `name` to whichever value matches the active
# PLC_TYPE. MATCHES, not STREQUAL, to stay consistent with the PLC_TYPE dispatch in the root
# CMakeLists.txt - which is also what guarantees PLC_TYPE is one of these three by the time
# this macro runs.
macro(_row name val_m val_xl val_g0b1)
    if(PLC_TYPE MATCHES "BMPLC_M")
        set(${name} ${val_m})
    elseif(PLC_TYPE MATCHES "BMPLC_XL")
        set(${name} ${val_xl})
    elseif(PLC_TYPE MATCHES "G0B1")
        set(${name} ${val_g0b1})
    endif()
endmacro()

#                                BMPLC_M          BMPLC_XL         G0B1
## HAL (also enabled by the services that need them)
_row(RHS_HAL_SPEAKER               OFF              ON               OFF)
_row(RHS_HAL_FLASH_EX              OFF              ON               OFF)
_row(RHS_HAL_RTC                   OFF              ON               OFF)
_row(RHS_HAL_I2C                   OFF              OFF              OFF)
_row(RHS_HAL_SERIAL                OFF              ON               OFF)
_row(RHS_HAL_CAN                   OFF              ON               OFF)
_row(RHS_HAL_RANDOM                OFF              ON               OFF)
_row(RHS_HAL_USB                   OFF              OFF              OFF)
_row(RHS_HAL_ETH                   OFF              ON               OFF)
_row(RHS_HAL_ADC                   OFF              OFF              ON)

## BSP / DRIVERS
_row(RHS_DRIVER_EEPROM             ON               OFF              ON)
_row(RHS_BSP_IO                    ON               ON               OFF)

## SERVICES
_row(RHS_SERVICE_NOTIFICATION      ON               ON               OFF)
_row(RHS_SERVICE_CAN_OPEN          ON               OFF              OFF)
_row(RHS_SERVICE_USB_BRIDGE        ON               ON               ON)    

_row(RHS_SERVICE_USB_CDC_NET       ON               ON               OFF)
_row(RHS_USB_CDC_NET_IP            "192.168.3.100"  "192.168.3.100"  "192.168.0.100")
_row(RHS_USB_CDC_NET_GATEWAY       "192.168.3.1"    "192.168.3.1"    "192.168.0.1")
_row(RHS_USB_CDC_NET_NETMASK       "255.255.255.0"  "255.255.255.0"  "255.255.255.0")

_row(RHS_SERVICE_ETH_NET           OFF              ON               OFF)
_row(RHS_ETH_NET_IP                "192.168.0.100"  "192.168.2.100"  "192.168.0.100")
_row(RHS_ETH_NET_GATEWAY           "192.168.0.1"    "192.168.2.1"    "192.168.0.1")
_row(RHS_ETH_NET_NETMASK           "255.255.255.0"  "255.255.255.0"  "255.255.255.0")

## TESTS
_row(RHS_TEST_EEPROM               ON               OFF              OFF)
_row(RHS_TEST_MEMMNG               ON               ON               ON)
_row(RHS_TEST_RECORDS              ON               ON               ON)
_row(RHS_TEST_FLASH_EX             OFF              ON               OFF)
_row(RHS_TEST_IO                   ON               ON               OFF)
_row(RHS_TEST_EXTI                 ON               ON               OFF)
_row(RHS_TEST_USB_BRIDGE           ON               ON               ON)
_row(RHS_TEST_USB_BRIDGE_APP       ON               ON               ON)
_row(RHS_TEST_USB_MOUNT            ON               ON               ON)
_row(RHS_TEST_ADC                  OFF              OFF              ON)
_row(RHS_TEST_CAN                  ON               ON               OFF)   
_row(RHS_TEST_SERIAL               OFF              ON               OFF)   
