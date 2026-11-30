cmake_minimum_required(VERSION 3.24)
project(serial_hal_test C)
set(CMAKE_C_STANDARD 11)

if(NOT TARGET rhs_hal_serial)
    message(FATAL_ERROR "RHS_TEST_SERIAL needs rhs_hal_serial built: turn on RHS_HAL_SERIAL")
endif()

add_library(${PROJECT_NAME} STATIC target/serial_hal_test.c)

target_include_directories(
        ${PROJECT_NAME} PUBLIC
        $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}>
)

target_link_libraries(
        ${PROJECT_NAME}
        PRIVATE
        rhs
        rhs_hal
        cli
)

test(rhs_serial_hal_test)
