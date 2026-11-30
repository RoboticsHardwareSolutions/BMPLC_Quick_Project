add_subdirectory(rlibhelper)
# Subprojects reference ${rlibhelper_SOURCE_DIR}/format.cmake; FetchContent would set it, but rlibhelper is vendored locally
set(rlibhelper_SOURCE_DIR ${CMAKE_CURRENT_SOURCE_DIR}/rlibhelper)

####################### FREERTOS lib ############################
add_library(freertos_config INTERFACE)

target_include_directories(freertos_config SYSTEM
        INTERFACE
        ../Core/Inc
)

target_compile_definitions(freertos_config
        INTERFACE
        projCOVERAGE_TEST=0
)

set(FREERTOS_HEAP "4" CACHE STRING "" FORCE)

get_directory_property(COMPILE_OPTS COMPILE_OPTIONS)
if(COMPILE_OPTS MATCHES "-mcpu=([^ ;]+)")
        set(TARGET_CPU ${CMAKE_MATCH_1})
        if(TARGET_CPU STREQUAL "cortex-m3")
                set(FREERTOS_PORT "GCC_ARM_CM3" CACHE STRING "" FORCE)
        elseif(TARGET_CPU STREQUAL "cortex-m4")
                if(COMPILE_OPTS MATCHES "-mfloat-abi=([^ ;]+)")
                        set(TARGET_FPU ${CMAKE_MATCH_1})
                        if(TARGET_FPU STREQUAL "hard")
                                set(FREERTOS_PORT "GCC_ARM_CM4F" CACHE STRING "" FORCE)
                        else()
                                set(FREERTOS_PORT "GCC_ARM_CM4_MPU" CACHE STRING "" FORCE)
                        endif()
                else()
                        set(FREERTOS_PORT "GCC_ARM_CM4_MPU" CACHE STRING "" FORCE)
                endif()
        elseif(TARGET_CPU STREQUAL "cortex-m7")
                set(FREERTOS_PORT "GCC_ARM_CM7" CACHE STRING "" FORCE)
        elseif(TARGET_CPU STREQUAL "cortex-m0plus")
                set(FREERTOS_PORT "GCC_ARM_CM0" CACHE STRING "" FORCE)
        endif()
endif()

add_subdirectory(freertos)

####################### RTT lib ############################
add_library(RTT STATIC
        RTT/RTT/SEGGER_RTT_ASM_ARMv7M.S
        RTT/RTT/SEGGER_RTT_printf.c
        RTT/RTT/SEGGER_RTT.c
)

target_compile_definitions(RTT PUBLIC -DBUFFER_SIZE_DOWN=64)
target_compile_definitions(RTT PUBLIC -DBUFFER_SIZE_UP=1024)

target_include_directories(RTT
        PUBLIC
        $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/RTT/RTT>
        $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/RTT/Config>
)

####################### SystemView lib ############################
if(RHS_SYSVIEW)
        add_library(SystemView STATIC
                SystemView/SYSVIEW/SEGGER_SYSVIEW.c
                SystemView/Sample/FreeRTOSV11/SEGGER_SYSVIEW_FreeRTOS.c
        )

        target_include_directories(SystemView
                PUBLIC
                $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/SystemView/SYSVIEW>
                $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/SystemView/SEGGER>
                $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/SystemView/Sample/FreeRTOSV11>
                # NOT SystemView/Config here: a target's own include dirs take
                # priority over ones inherited from a PRIVATE dependency, so
                # listing it here would shadow our Core/Inc SEGGER_SYSVIEW_Conf.h
                # override with the vendored (unconfigured) copy -- Global.h
                # (the only thing needed from SystemView/Config) still reaches
                # these sources via the freertos_kernel -> freertos_config
                # include chain below, correctly ordered after Core/Inc.
        )

        target_link_libraries(SystemView PRIVATE freertos_kernel RTT)
        if(RHS_SYSVIEW_BUFFER_SIZE)
                target_compile_definitions(SystemView PRIVATE RHS_SYSVIEW_BUFFER_SIZE=${RHS_SYSVIEW_BUFFER_SIZE})
        endif()

        # freertos_kernel's tasks.c calls SYSVIEW_AddTask()/SYSVIEW_DeleteTask()
        # (via the traceTASK_CREATE/DELETE macros FreeRTOSConfig.h now pulls
        # in) -- CMake doesn't see that header-only reverse dependency on its
        # own, and gets the static-archive link order wrong (SystemView
        # before freertos_kernel) without this explicit edge. Static libs may
        # cycle in target_link_libraries(); CMake repeats them on the final
        # link line as needed.
        target_link_libraries(freertos_kernel PUBLIC SystemView)

        # FreeRTOSConfig.h's trace hooks (traceTASK_SWITCHED_IN, etc.) need
        # SEGGER_SYSVIEW_FreeRTOS.h and RHS_SYSVIEW on every freertos_config
        # consumer, not just the SystemView lib itself.
        target_include_directories(freertos_config SYSTEM
                INTERFACE
                ${CMAKE_CURRENT_SOURCE_DIR}/SystemView/SYSVIEW
                ${CMAKE_CURRENT_SOURCE_DIR}/SystemView/SEGGER
                ${CMAKE_CURRENT_SOURCE_DIR}/SystemView/Sample/FreeRTOSV11
                ${CMAKE_CURRENT_SOURCE_DIR}/SystemView/Config
                # SEGGER_SYSVIEW_ConfDefaults.h unconditionally pulls in RTT's
                # own SEGGER_RTT_ConfDefaults.h, which in turn pulls in
                # SEGGER_RTT_Conf.h (RTT >= V8.58, needed since SystemView
                # V4.12.0 depends on that split).
                ${CMAKE_CURRENT_SOURCE_DIR}/RTT/RTT
                ${CMAKE_CURRENT_SOURCE_DIR}/RTT/Config
        )
        target_compile_definitions(freertos_config INTERFACE RHS_SYSVIEW)
endif()

####################### mlib ############################
add_library(mlib INTERFACE)

target_include_directories(mlib
        INTERFACE
        ${CMAKE_CURRENT_SOURCE_DIR}/mlib
)

if(RHS_SERVICE_USB_BRIDGE OR RHS_SERVICE_USB_CDC_NET)
        ####################### USB lib ############################
        add_library(tinyusb STATIC
                tinyusb/src/tusb.c
                tinyusb/src/common/tusb_fifo.c
                tinyusb/src/device/usbd.c
                tinyusb/src/class/cdc/cdc_device.c
                rhs/hal/rhs_hal_usb/usb_descriptors.c
        )

        # Choose portable-driver by target MCU
        if(TARGET_CPU STREQUAL "cortex-m3" OR TARGET_CPU STREQUAL "cortex-m0plus") # STM32F103, STM32G0B1 — USB FSDev
                target_sources(tinyusb PRIVATE
                        tinyusb/src/portable/st/stm32_fsdev/dcd_stm32_fsdev.c
                        tinyusb/src/portable/st/stm32_fsdev/fsdev_common.c
                )
        else() # cortex-m4/m7 → STM32F4 / STM32F7 — Synopsys DWC2
                target_sources(tinyusb PRIVATE
                        tinyusb/src/portable/synopsys/dwc2/dcd_dwc2.c
                        tinyusb/src/portable/synopsys/dwc2/dwc2_common.c
                )
                target_include_directories(tinyusb
                        PUBLIC
                        ${CMAKE_CURRENT_SOURCE_DIR}/tinyusb/src/portable/synopsys/dwc2
                )
        endif()

        target_include_directories(tinyusb
                PUBLIC
                ${CMAKE_CURRENT_SOURCE_DIR}/tinyusb/src
        )
        # NCM: usb_cdc_net and the usb_bridge eth target
        if(RHS_SERVICE_USB_CDC_NET OR (RHS_SERVICE_USB_BRIDGE AND RHS_HAL_ETH))
                target_compile_definitions(tinyusb PUBLIC CFG_TUD_NCM)
                target_include_directories(tinyusb PUBLIC
                        ${CMAKE_CURRENT_SOURCE_DIR}/tinyusb/lib/networking
                )
                target_sources(tinyusb
                        PRIVATE
                        tinyusb/lib/networking/rndis_reports.c
                        tinyusb/src/class/net/ecm_rndis_device.c
                        tinyusb/src/class/net/ncm_device.c
                )
        endif()


        target_compile_options(tinyusb PRIVATE -Wno-conversion -Wno-sign-conversion)
        target_link_libraries(tinyusb PRIVATE freertos_kernel)
endif()

####################### MOGOOSE lib ############################
if(RHS_SERVICE_ETH_NET OR RHS_SERVICE_USB_CDC_NET OR (RHS_SERVICE_USB_BRIDGE AND RHS_HAL_ETH))
        add_library(mongoose mongoose/mongoose.c)
        set_target_properties(mongoose
                PROPERTIES
                MONGOOSE_DIR "${CMAKE_CURRENT_SOURCE_DIR}/mongoose"
        )
        target_include_directories(mongoose
                PUBLIC
                $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/mongoose>
                $<INSTALL_INTERFACE:mongoose>)
        target_link_libraries(mongoose
                PUBLIC
                freertos_kernel
        )
endif()

####################### RHS lib ############################

add_subdirectory(rhs)
add_subdirectory(runit)
add_subdirectory(rtimer)
add_subdirectory(co_stack)
