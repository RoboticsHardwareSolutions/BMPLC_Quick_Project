# core directory

Board glue between the STM32 HAL, the third-party middleware and the RHS framework: the
configuration headers and the family-specific start-up / HAL integration files the firmware needs
on top of `thirdparty/rhs`. `toolchains/common.cmake` puts `core/inc`, `core/inc/<family>` on the
include path and compiles `core/src/*.c` plus `core/src/<family>/` of the selected board.

Exactly one family is built at a time, selected by `PLC_TYPE` (`BMPLC_M` → `f1`, `BMPLC_XL` → `f7`,
`G0B1` → `g0`) through `MCU_FAMILY` in `toolchains/plc_*.cmake`.

## File map

### `core/inc` — configuration headers

| File | Content |
|---|---|
| `FreeRTOSConfig.h` | Kernel configuration: static and dynamic allocation, idle/timer task memory from `main.c`, stack-overflow and `malloc` hooks, run-time statistics; `configTOTAL_HEAP_SIZE` per board |
| `co_config_custom.h` | Compile-time configuration of the CANopen stack (`thirdparty/co_stack`) |
| `mongoose_config.h` | Build options of the Mongoose networking library (`MG_*`) |
| `tusb_config.h` | TinyUSB device configuration (classes, endpoints, FreeRTOS OS glue); picks the port from the device define the toolchain sets (`STM32F103xE`, `STM32F765xx`, `STM32G0B1xx`) |
| `f1/stm32f1xx_hal_conf.h` | Enabled HAL modules and timeouts — BMPLC_M |
| `f7/stm32f7xx_hal_conf.h` | Enabled HAL modules and timeouts — BMPLC_XL |
| `g0/stm32g0xx_hal_conf.h` | Enabled HAL modules and timeouts — G0B1 |

### `core/src` — runtime support

| File | Content |
|---|---|
| `syscalls.c` | newlib syscall stubs; `_write()` forwards to the weak `__io_putchar()` |
| `sysmem.c` | `_sbrk()` — the newlib heap between `_end` and the stack reserve from the linker script (FreeRTOS tasks use their own heap, see `FreeRTOSConfig.h`) |

### `core/src/<family>` — start-up and HAL integration

| File | Content |
|---|---|
| `system_stm32f1xx.c` / `f7` / `g0` | CMSIS system file: vector table, `SystemInit()`, `SystemCoreClock` |
| `stm32f1xx_hal_msp.c` / `stm32g0xx_hal_msp.c` | HAL MSP init/de-init of the peripherals the HAL drives directly (f7 ships no MSP file: its peripherals are initialised by the `rhs_hal_*` modules, everything else keeps the weak HAL defaults) |
| `stm32f1xx_hal_timebase_tim.c` (TIM2), `stm32f7xx_hal_timebase_tim.c` (TIM7), `stm32g0xx_hal_timebase_tim.c` (TIM14) | HAL time base on a hardware timer instead of SysTick (SysTick belongs to FreeRTOS); the update interrupt calls `HAL_IncTick()` |

## Notes

- Change files here when touching platform-level behaviour: clocks in `main.c`'s
  `SystemClock_Config()`, HAL module enables, middleware compile-time options, libc runtime.
- `toolchains/common.cmake` excludes `*_template.c` from the HAL sources and adds the startup
  file from `thirdparty/stm32<family>_cmsis`; the linker scripts and SVD files live next to it in
  `toolchains/`.
