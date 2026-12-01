# Temporarily out of the build: cdc_net_hello_rhs auto-starts USB CDC-NET unconditionally at boot
# (cdc_net_hello_rhs_start_up()), which raced with usb_bridge's Eth target for the single-slot
# rhs_hal_cdc_net_set() ops and for the USB interface descriptor -- a stray `usb eth ...`/`usb
# ethernet ...` CLI command hit rhs_assert(s_ops == NULL) and crashed the board. eth_net_hello_rhs
# has the analogous conflict on the physical Ethernet MAC (rhs_hal_eth_init() has no ownership
# guard either). Disabled here rather than fixed in place: the apps' own fate (rework vs removal)
# is still open. Re-enabling either needs that arbitration sorted first. The directories and
# sources are untouched -- only not built.
#
# Confirmed the hard way (2026-12-01, BMPLC_XL, TEST_PROFILE=eth): with cdc_net_hello_rhs back in
# the build, its boot-time usb_cdc_net_start() owns the USB interface slot, and the first
# usb_bridge target switch after an Eth session (eth -> rs232,
# test_usb_bridge_eth_app.py::test_stop_and_switch_target) HardFaults 100% -- set_interface()
# calls the service's cdc_deinit() -> net_stop() on a Net* context that the earlier interface
# shuffling already tore down (use-after-free in rhs_message_queue_put).
#
# if(RHS_SERVICE_USB_CDC_NET OR RHS_SERVICE_ETH_NET)
#     add_subdirectory(../frontend "${CMAKE_CURRENT_BINARY_DIR}/frontend")
# endif()
#
# if(RHS_SERVICE_USB_CDC_NET)
#     add_subdirectory(cdc_net_hello_rhs)
# endif()
# if(RHS_SERVICE_ETH_NET)
#     add_subdirectory(eth_net_hello_rhs)
# endif()
