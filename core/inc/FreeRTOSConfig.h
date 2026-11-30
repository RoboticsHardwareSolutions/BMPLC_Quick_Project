#ifndef FREERTOS_CONFIG_H
#define FREERTOS_CONFIG_H

#if defined(__ICCARM__) || defined(__CC_ARM) || defined(__GNUC__)
#    include <stdint.h>
extern uint32_t SystemCoreClock;
#endif

#if defined(BMPLC_XL)
#    include "stm32f7xx.h"
#    ifndef configTOTAL_HEAP_SIZE
#        define configTOTAL_HEAP_SIZE ((size_t) 64 * 1024)
#    endif
#elif defined(BMPLC_M)
#    include "stm32f1xx.h"
#    ifndef configTOTAL_HEAP_SIZE
/* +2304B reclaimed from shrinking the USB NCM NTB buffers (tusb_config.h); real
 * hardware testing showed this heap hitting 0 free bytes from ordinary CLI use
 * (can_open -f filter-list growth), so the reclaimed RAM goes back to the heap
 * pool rather than sitting idle as extra stack margin.
 * +2048B on top of that: free_heap measured only 3440B at boot (minimum_free_heap
 * 2920B) before even starting anything -- `usb can app`'s UsbBridge thread stack
 * alone (USB_BRIDGE_STACK_SIZE, usb_bridge.c) is a 2048B malloc(), so the CAN
 * rx_queue allocation right after it (usb_bridge_can.c's can_backend_start())
 * had nothing left and hit FreeRTOS's `configASSERT(pxNewQueue)` in queue.c --
 * a hard crash, not a graceful failure. Linker RAM margin before this bump was
 * 3800B (65536 - 61736 used), so +2048B here still leaves ~1750B of margin. */
#        define configTOTAL_HEAP_SIZE ((size_t) 40 * 1024 + 2304 + 2048)
#    endif
#elif defined(STM32F405xx) || defined(STM32F407xx)
#    include "stm32f4xx.h"
#    ifndef CMSIS_device_header
#        define CMSIS_device_header "stm32f4xx.h"
#    endif /* CMSIS_device_header */
#elif defined(STM32G0B1xx)
#    include "stm32g0xx.h"
#    ifndef CMSIS_device_header
#        define CMSIS_device_header "stm32g0xx.h"
#    endif /* CMSIS_device_header */
#    ifndef configTOTAL_HEAP_SIZE
#        define configTOTAL_HEAP_SIZE ((size_t) 64 * 1024)
#    endif
#else
#    error "Unsupported STM32 series. It is necessary to define DWT->CYCCNT"
#endif

#define configENABLE_FPU 1
#define configENABLE_MPU 0

#define configUSE_PREEMPTION 1
#define configSUPPORT_STATIC_ALLOCATION 1
#define configSUPPORT_DYNAMIC_ALLOCATION 1
#define configUSE_IDLE_HOOK 0
#define configUSE_TICK_HOOK 0
#define configCPU_CLOCK_HZ (SystemCoreClock)
#define configTICK_RATE_HZ ((TickType_t) 1000)
#define configMAX_PRIORITIES (56)
#define configMINIMAL_STACK_SIZE ((uint16_t) 128)
#ifndef configTOTAL_HEAP_SIZE
#    define configTOTAL_HEAP_SIZE ((size_t) 20 * 1024)
#endif
#define configMAX_TASK_NAME_LEN (16)
#define configUSE_TRACE_FACILITY 1
#define configUSE_16_BIT_TICKS 0
#define configUSE_MUTEXES 1
#define configQUEUE_REGISTRY_SIZE 8
#define configCHECK_FOR_STACK_OVERFLOW 2
#define configUSE_RECURSIVE_MUTEXES 1
#define configUSE_COUNTING_SEMAPHORES 1
#define configRECORD_STACK_HIGH_ADDRESS 1
#define configUSE_STATS_FORMATTING_FUNCTIONS 1
#define configUSE_PORT_OPTIMISED_TASK_SELECTION 0

/* Defaults to size_t for backward compatibility, but can be changed
   if lengths will always be less than the number of bytes in a size_t. */
#define configMESSAGE_BUFFER_LENGTH_TYPE size_t
#define configNUM_THREAD_LOCAL_STORAGE_POINTERS 1
/* USER CODE END MESSAGE_BUFFER_LENGTH_TYPE */
#define configIDLE_TASK_NAME "(-_-)"
#define configIDLE_TASK_STACK_DEPTH 128

/* Co-routine definitions. */
#define configUSE_CO_ROUTINES 0
#define configMAX_CO_ROUTINE_PRIORITIES (2)

/* Software timer definitions. */
#define configUSE_TIMERS 1
#define configTIMER_TASK_PRIORITY (55)
#define configTIMER_QUEUE_LENGTH 10
#define configTIMER_TASK_STACK_DEPTH 256

/* The following flag must be enabled only when using newlib */
#define configUSE_NEWLIB_REENTRANT 1

/* Set the following definitions to 1 to include the API function, or zero
to exclude the API function. */
#define INCLUDE_vTaskPrioritySet 1
#define INCLUDE_uxTaskPriorityGet 1
#define INCLUDE_vTaskDelete 1
#define INCLUDE_vTaskCleanUpResources 0
#define INCLUDE_vTaskSuspend 1
#define INCLUDE_vTaskDelayUntil 1
#define INCLUDE_vTaskDelay 1
#define INCLUDE_xTaskGetSchedulerState 1
#define INCLUDE_xTimerPendFunctionCall 1
#define INCLUDE_xQueueGetMutexHolder 1
#define INCLUDE_uxTaskGetStackHighWaterMark 1
#define INCLUDE_eTaskGetState 1
#define INCLUDE_xTaskGetIdleTaskHandle 1
#define INCLUDE_xTaskGetCurrentTaskHandle 1
#define INCLUDE_pxTaskGetStackStart 1

#define configTASK_NOTIFICATION_ARRAY_ENTRIES 3

extern __attribute__((naked, __noreturn__)) void rhs_thread_catch(void);
/* Use rhs_thread_catch directly (no +2 offset) — it is a naked function whose
 * first CFI rule is .cfi_undefined lr, so DWARF-based debuggers stop unwinding
 * here and will not show garbage frames below task entry points. */
#define configTASK_RETURN_ADDRESS rhs_thread_catch

#define USE_FreeRTOS_HEAP_4

#define configGENERATE_RUN_TIME_STATS 1
extern uint32_t rhs_hal_cortex_get_ticks(void);
#define portGET_RUN_TIME_COUNTER_VALUE() (rhs_hal_cortex_get_ticks())

#define portCONFIGURE_TIMER_FOR_RUN_TIME_STATS()

/* Cortex-M specific definitions. */
#ifdef __NVIC_PRIO_BITS
/* __BVIC_PRIO_BITS will be specified when CMSIS is being used. */
#    define configPRIO_BITS __NVIC_PRIO_BITS
#else
#    define configPRIO_BITS 4
#endif

/* The lowest interrupt priority that can be used in a call to a "set priority"
function. */
#define configLIBRARY_LOWEST_INTERRUPT_PRIORITY 15

/* The highest interrupt priority that can be used by any interrupt service
routine that makes calls to interrupt safe FreeRTOS API functions.  DO NOT CALL
INTERRUPT SAFE FREERTOS API FUNCTIONS FROM ANY INTERRUPT THAT HAS A HIGHER
PRIORITY THAN THIS! (higher priorities are lower numeric values. */
#define configLIBRARY_MAX_SYSCALL_INTERRUPT_PRIORITY 5

/* Interrupt priorities used by the kernel port layer itself.  These are generic
to all Cortex-M ports, and do not rely on any particular library functions. */
#define configKERNEL_INTERRUPT_PRIORITY (configLIBRARY_LOWEST_INTERRUPT_PRIORITY << (8 - configPRIO_BITS))
/* !!!! configMAX_SYSCALL_INTERRUPT_PRIORITY must not be set to zero !!!!
See http://www.FreeRTOS.org/RTOS-Cortex-M3-M4.html. */
#define configMAX_SYSCALL_INTERRUPT_PRIORITY (configLIBRARY_MAX_SYSCALL_INTERRUPT_PRIORITY << (8 - configPRIO_BITS))

/* Normal assert() semantics without relying on the provision of an assert.h
header file. */
extern _Noreturn void __rhs_crash_implementation(const char* file, int line, char* m);
#define configASSERT(x)                                                    \
    if ((x) == 0)                                                          \
    {                                                                      \
        __rhs_crash_implementation(__FILE__, __LINE__, "FreeRTOS Assert"); \
    }

/* Definitions that map the FreeRTOS port interrupt handlers to their CMSIS
standard names. */
#define vPortSVCHandler SVC_Handler
#define xPortPendSVHandler PendSV_Handler

#define USE_CUSTOM_SYSTICK_HANDLER_IMPLEMENTATION 1
#define configRECORD_STACK_HIGH_ADDRESS 1

/* IMPORTANT: This define is commented when used with STM32Cube firmware, when the timebase source is SysTick,
              to prevent overwriting SysTick_Handler defined within STM32Cube HAL */

#define xPortSysTickHandler SysTick_Handler

#ifdef RHS_SYSVIEW
#include "SEGGER_SYSVIEW_FreeRTOS.h"
#endif

#endif /* FREERTOS_CONFIG_H */
