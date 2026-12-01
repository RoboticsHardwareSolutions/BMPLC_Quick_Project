/* App mode test application for usb_bridge, driven over RTT by the host tests in ../testbench/.
 *
 *   usb_bridge_echo can|rs232|rs485|rs422   start the bridge in App mode with the echo callback
 *                                     (restarts if running)
 *   usb_bridge_echo can|rs232|rs485|rs422 both   same target, Both/BridgeApp mode instead -- the echo
 *                                     callback stays registered while the physical bus is also bridged
 *                                     to USB (see usb_bridge.h's UsbBridgeModeBridgeApp)
 *   usb_bridge_echo eth               Eth, App mode, raw-frame echo (echo_on_eth below) -- needs
 *                                     RHS_HAL_ETH or RHS_SERVICE_USB_CDC_NET (either provides the USB
 *                                     NCM/App-mode side; only Both/Bridge need RHS_HAL_ETH itself --
 *                                     BMPLC_XL only, see usb_bridge_eth.c). Compiled out entirely
 *                                     (and absent from this command's own usage text) without either.
 *   usb_bridge_echo eth both          Eth, Both/BridgeApp mode -- same prerequisite as "eth" above;
 *                                     BridgeApp specifically also needs RHS_HAL_ETH (BMPLC_XL only)
 *   usb_bridge_echo eth ip            Eth, App mode, with a mongoose DHCP server instead of the raw-frame
 *                                     echo above -- the host gets a real IPv4 address automatically (no
 *                                     ifconfig/sudo needed host-side), so host tests can use plain
 *                                     ping/sockets instead of raw L2 (scapy + /dev/bpf*, which needs
 *                                     host-side root/group setup). Device side is USB_BRIDGE_ECHO_ETH_IP
 *                                     (CMakeLists.txt, from the project's RHS_USB_CDC_NET_IP config);
 *                                     mongoose leases out the rest of that /24. Same prerequisite as "eth".
 *   usb_bridge_echo stop              stop it
 *   usb_bridge_echo burst <n>         RS232/RS485: send n counter bytes (i & 0xFF) from the CLI thread (queue path)
 *   usb_bridge_echo state             print the bridge state
 *
 * CAN echo, frames from the host:
 *   data frame id          -> same frame with id + 1 (std ids wrap at 0x7FF, ext ids at 0x1FFFFFFF)
 *   RTR frame id, DLC n    -> data frame id + 1, DLC n, payload 0, 1, .. n-1
 *   std 0x7FF [01 hi lo]   -> burst of (hi << 8 | lo) std frames 0x100, payload = 16-bit big endian sequence number
 *   std 0x7FF [02]         -> start a periodic sender: std frame 0x101 every 10 ms with a 16-bit sequence number,
 *                             sent from the timer thread (queue path)
 *   std 0x7FF [03]         -> stop the periodic sender
 * RS232/RS485 echo: bytes from the host come back unchanged (sent from the callback, direct path).
 * Eth echo: the L2 frame comes back with its destination/source MAC (the first 12 bytes) swapped, payload and
 *   EtherType unchanged -- a visible marker that distinguishes the echo copy from a pass-through copy in Both mode
 *   (unlike RS232/RS485's byte-identical echo, which test_usb_bridge_serial_both.py can only tell apart by
 *   count/order).
 */
#include "rhs.h"
#include "cli.h"
#include "usb_bridge.h"
#if defined(RHS_HAL_ETH) || defined(RHS_SERVICE_USB_CDC_NET)
#    include "mongoose.h"  // "eth ip"'s DHCP server -- see that section below for why this guard
#endif

#define TAG "usb_bridge_echo"

#define ECHO_CONTROL_ID 0x7FF
#define ECHO_CMD_BURST 0x01
#define ECHO_CMD_PERIODIC_START 0x02
#define ECHO_CMD_PERIODIC_STOP 0x03
#define ECHO_BURST_ID 0x100
#define ECHO_PERIODIC_ID 0x101
#define ECHO_PERIODIC_MS 10
#define ECHO_BURST_CHUNK 64

typedef struct
{
    UsbBridge* bridge;
    RHSTimer*  timer;
    uint16_t   seq;
} UsbBridgeEcho;

static UsbBridgeEcho echo = {0};

/*********************************** CAN ************************************/

static void echo_periodic(void* context)
{
    UNUSED(context);
    RHSHalCANFrameType frame = {.id = ECHO_PERIODIC_ID, .len = 2, .type = FrameTypeStdID};
    frame.payload[0]         = (uint8_t) (echo.seq >> 8);
    frame.payload[1]         = (uint8_t) echo.seq;
    echo.seq++;
    usb_bridge_can_send(echo.bridge, UsbBridgePortUsb, &frame);
}

static void echo_can_burst(uint16_t count)
{
    RHSHalCANFrameType frame = {.id = ECHO_BURST_ID, .len = 2, .type = FrameTypeStdID};
    for (uint32_t i = 0; i < count; i++)
    {
        frame.payload[0] = (uint8_t) (i >> 8);
        frame.payload[1] = (uint8_t) i;
        usb_bridge_can_send(echo.bridge, UsbBridgePortUsb, &frame);
    }
}

static void echo_on_can(UsbBridgePort from, const RHSHalCANFrameType* frame, void* context)
{
    UNUSED(from);
    UNUSED(context);

    if (frame->type == FrameTypeStdID && frame->id == ECHO_CONTROL_ID && !frame->rtr)
    {
        if (frame->len >= 3 && frame->payload[0] == ECHO_CMD_BURST)
        {
            echo_can_burst((uint16_t) ((frame->payload[1] << 8) | frame->payload[2]));
        }
        else if (frame->len >= 1 && frame->payload[0] == ECHO_CMD_PERIODIC_START)
        {
            echo.seq = 0;
            rhs_timer_start(echo.timer, ECHO_PERIODIC_MS);
        }
        else if (frame->len >= 1 && frame->payload[0] == ECHO_CMD_PERIODIC_STOP)
        {
            rhs_timer_stop(echo.timer);
        }
        return;
    }

    RHSHalCANFrameType reply = *frame;
    reply.id                 = (frame->id + 1) & (frame->type == FrameTypeExtID ? 0x1FFFFFFFU : 0x7FFU);
    if (frame->rtr)
    {
        reply.rtr = false;
        for (uint8_t i = 0; i < reply.len; i++)
        {
            reply.payload[i] = i;
        }
    }
    usb_bridge_can_send(echo.bridge, UsbBridgePortUsb, &reply);
}

/*********************************** OPEN CALLBACK ************************************/

/* Demo for UsbBridgeOpenCallback (usb_bridge.h). "open changed: " is a distinct marker from
 * echo_state()'s own polled "open: %d" line, so a host test can tell "the callback fired" apart from
 * "the state happens to read open right now". */
static void echo_on_open(bool open, void* context)
{
    UNUSED(context);
    printf("open changed: %d\r\n", (int) open);
}

/*********************************** SERIAL ************************************/

static void echo_on_data(UsbBridgePort from, const uint8_t* data, size_t len, void* context)
{
    UNUSED(from);
    UNUSED(context);
    usb_bridge_data_send(echo.bridge, UsbBridgePortUsb, data, len);
}

static void echo_data_burst(uint32_t count)
{
    uint8_t  chunk[ECHO_BURST_CHUNK];
    uint32_t sent = 0;
    while (sent < count)
    {
        uint32_t len = count - sent < sizeof(chunk) ? count - sent : sizeof(chunk);
        for (uint32_t i = 0; i < len; i++)
        {
            chunk[i] = (uint8_t) (sent + i);
        }
        // Queue path: wait while the bridge queue is full
        while (!usb_bridge_data_send(echo.bridge, UsbBridgePortUsb, chunk, len))
        {
            rhs_delay_ms(1);
        }
        sent += len;
    }
}

/*********************************** ETH ************************************/

#if defined(RHS_HAL_ETH) || defined(RHS_SERVICE_USB_CDC_NET)

#define ECHO_ETH_MAX_FRAME 1536  /* >= CFG_TUD_NET_MTU (1514, rhs_hal_cdc_net.c) plus headroom */

/* Swap destination/source MAC (the first 12 bytes of an Ethernet frame) and echo the rest unchanged -- see the
 * file header comment for why this (rather than a byte-identical echo) is used for the Eth target.
 * `reply` is static, not a local: this callback runs deep in the bridge thread's call chain (worker -> poll() ->
 * tud_task() -> tud_network_recv_cb() -> here, all on USB_BRIDGE_STACK_SIZE's 2048-byte stack, usb_bridge.c) --
 * a 1536-byte local array on top of that chain risks a silent stack overflow. Single bridge instance, callback
 * only ever runs serially on this one thread, so a static buffer is safe here. */
static void echo_on_eth(UsbBridgePort from, const uint8_t* data, size_t len, void* context)
{
    UNUSED(from);
    UNUSED(context);
    if (len < 12 || len > ECHO_ETH_MAX_FRAME)
    {
        return;
    }
    static uint8_t reply[ECHO_ETH_MAX_FRAME];
    memcpy(reply, data, len);
    for (uint8_t i = 0; i < 6; i++)
    {
        uint8_t tmp   = reply[i];
        reply[i]      = reply[i + 6];
        reply[i + 6]  = tmp;
    }
    usb_bridge_data_send(echo.bridge, UsbBridgePortUsb, reply, len);
}

/* `usb_bridge_echo burst <n>` for the Eth target: sends n frames from the CLI thread, exercising
 * usb_bridge_data_send()'s queued path (caller is not the bridge thread) -- unlike echo_on_eth()'s
 * replies, which run on the bridge thread already (direct path, triggered by an inbound USB frame).
 * ECHO_ETH_BURST_ETHERTYPE is distinct from test_usb_bridge_eth_app.py's 0x88B5 and
 * test_usb_bridge_eth_both.py's 0x88B6, so a host test can filter this traffic from either. */
#define ECHO_ETH_BURST_ETHERTYPE 0x88B7
#define ECHO_ETH_BURST_LEN 60 /* 14-byte header + 46-byte payload: the wire-minimum frame size */

static bool echo_eth_burst(uint32_t count, UsbBridgePort to)
{
    uint8_t frame[ECHO_ETH_BURST_LEN] = {0xAA, 0xAA, 0xAA, 0xAA, 0xAA, 0xAA, 0xBB, 0xBB, 0xBB, 0xBB, 0xBB, 0xBB};
    frame[12] = (uint8_t) (ECHO_ETH_BURST_ETHERTYPE >> 8);
    frame[13] = (uint8_t) ECHO_ETH_BURST_ETHERTYPE;

    for (uint32_t i = 0; i < count; i++)
    {
        frame[14] = (uint8_t) (i >> 8);
        frame[15] = (uint8_t) i;
        // Retry on a full app_queue (same pattern as echo_data_burst()) -- but BOUNDED for the
        // device port: usb_bridge_data_send() returns false immediately and forever when `to`
        // includes UsbBridgePortDevice in App mode (usb_bridge_app_send()'s has_device() guard,
        // usb_bridge.h's "Sending to UsbBridgePortDevice in UsbBridgeModeApp fails"), so an
        // unbounded wait would hang the CLI there, and the host contract test needs the failure
        // REPORTED. 2 s of retries is far above any legitimate queue-full stall (the worker drains
        // several frames per ms once awake), so Both-mode device bursts never trip it.
        bool sent = false;
        if (to == UsbBridgePortUsb)
        {
            while (!(sent = usb_bridge_data_send(echo.bridge, to, frame, sizeof(frame))))
            {
                rhs_delay_ms(1);
            }
        }
        else
        {
            for (uint32_t tries = 0;
                 tries < 2000 && !(sent = usb_bridge_data_send(echo.bridge, to, frame, sizeof(frame)));
                 tries++)
            {
                rhs_delay_ms(1);
            }
        }
        if (!sent)
        {
            printf("burst send failed at %lu\r\n", (unsigned long) i);
            return false;
        }
    }
    return true;
}

#endif  // defined(RHS_HAL_ETH) || defined(RHS_SERVICE_USB_CDC_NET)

/*********************************** ETH IP (DHCP) ************************************/

#if defined(RHS_HAL_ETH) || defined(RHS_SERVICE_USB_CDC_NET)

/* Minimal mongoose TCP/IP endpoint layered directly on usb_bridge's App-mode data API --
 * usb_bridge_set_data_callback()/usb_bridge_data_send(), the exact same contract echo_on_eth()
 * above uses. No TinyUSB/rhs_hal_cdc_net involvement here: usb_bridge_eth.c already owns that (its
 * backend_ctx's eth->ops), we just sit on top as "the application" (usb_bridge.h: App mode -- "the
 * device is not used", i.e. usb_bridge itself puts no assumptions on what the app does with the
 * bytes). Proves usb_bridge's Eth App mode is sufficient to host a real IP stack, the same way
 * usb_cdc_net.c hosts one directly on rhs_hal_cdc_net -- see that file for the pattern this mirrors.
 *
 * Threading: eth_net_poll_thread() is the only thread that ever touches eth_net.mgr/ifp except for
 * mg_tcpip_qwrite() from echo_on_eth_ip() (the bridge worker thread, via the usb_bridge data
 * callback contract) -- a single-producer/single-consumer handoff through ifp.recv_queue, the same
 * pattern usb_bridge_eth.c itself uses for its ISR-to-worker-thread ETH RX queue. eth_net_tx() runs
 * on eth_net_poll_thread, a different thread than the bridge worker -- usb_bridge_data_send()
 * already handles that case (queues through bridge->app_queue instead of sending directly). */

#define ETH_NET_POLL_STACK_SIZE 4096  /* mg_mgr_poll() runs actual ARP/DHCP/ICMP/IP processing, not a
                                       * thin callback -- 2048 (same as USB_BRIDGE_STACK_SIZE, which
                                       * only runs plain byte/frame echo) corrupted the heap on real
                                       * hardware (stack overflow into adjacent heap metadata is the
                                       * leading theory -- see TODO.md's "Eth (usb_bridge)" entry) */
#define ETH_NET_POLL_MS 10

typedef struct
{
    struct mg_mgr          mgr;
    struct mg_tcpip_if     ifp;
    struct mg_tcpip_driver driver;
    RHSThread*             poll_thread;
    volatile bool          running;
    bool                   active;  /**< mg_tcpip_init() done, not yet mg_tcpip_free()'d -- see
                                      *   eth_net_stop_poll()/eth_net_free()'s split for why this
                                      *   needs its own flag (poll_thread is already NULL again by
                                      *   the time eth_net_free() runs) */
} EthNet;

static EthNet eth_net = {0};

/* USB_BRIDGE_ECHO_ETH_IP/_NETMASK (CMakeLists.txt) come from the project's existing
 * RHS_USB_CDC_NET_IP/_NETMASK config (toolchains/plc_m.cmake / plc_xl.cmake) -- the same address
 * usb_cdc_net.c's own DHCP server would use, were anything still starting that service, rather than
 * a separate hardcoded value here. Parsed with sscanf(), not net_utils' string_to_ip(): pulling in
 * net_utils for one conversion isn't worth the extra link dependency. */
static uint32_t parse_ipv4(const char* s)
{
    unsigned a, b, c, d;
    // USB_BRIDGE_ECHO_ETH_IP/_NETMASK are compile-time CMake config (CMakeLists.txt), never user
    // input -- a mismatch here is a build misconfiguration, not a runtime condition to handle
    // gracefully. rhs_assert() over a silent `return 0` (a bogus-but-valid-looking 0.0.0.0): that
    // would otherwise surface as mongoose silently misbehaving with no indication why.
    rhs_assert(sscanf(s, "%u.%u.%u.%u", &a, &b, &c, &d) == 4);
    return MG_IPV4(a, b, c, d);
}

static size_t eth_net_tx(const void* buf, size_t len, struct mg_tcpip_if* ifp)
{
    UNUSED(ifp);
    // Not a thread race -- confirmed by reading mongoose.c: this NULL case is eth_net_free()'s own
    // mg_mgr_free() call, same CLI thread, running strictly AFTER echo_stop() has already set
    // echo.bridge = NULL. mg_mgr_free() does `for (c = mgr->conns; ...) c->is_closing = 1;
    // mg_mgr_poll(mgr, 0);` before freeing anything -- one last graceful-close poll that CAN still
    // call ifp->driver->tx() (i.e. this function) if some connection has something to flush on the
    // way out. Observed as intermittent (rhs_assert(bridge) in usb_bridge.c's usb_bridge_data_send(),
    // real hardware, 2026-11-30) specifically because it only fires when there IS something to flush
    // at that exact moment -- not on every stop.
    //
    // Reordering echo_stop() to call eth_net_free() (hence this final flush) BEFORE usb_bridge_stop()
    // was considered and rejected: that would let this flush reach a still-live bridge, but at the
    // cost of a real cross-thread hazard instead -- the bridge worker thread would still be running
    // during mg_mgr_free()'s mg_mgr_poll(mgr, 0), and a USB frame arriving in that window would call
    // echo_on_eth_ip() -> mg_tcpip_qwrite() on the same ifp/mgr mg_mgr_free() is concurrently tearing
    // down. Current order (stop the bridge worker fully first, so nothing can feed mongoose any more,
    // then free mongoose) trades a harmless dropped final packet for avoiding that race -- this guard
    // is that trade-off's permanent, correct half, not a stand-in for a cleaner fix.
    if (echo.bridge == NULL)
    {
        return 0;
    }
    return usb_bridge_data_send(echo.bridge, UsbBridgePortUsb, buf, len) ? len : 0;
}

static bool eth_net_poll(struct mg_tcpip_if* ifp, bool once_a_second)
{
    UNUSED(ifp);
    UNUSED(once_a_second);
    return true;  // usb_bridge/usb_bridge_echo already track real USB link state (echo_state()); this
                   // driver has no separate link of its own to report.
}

static int32_t eth_net_poll_thread(void* context)
{
    UNUSED(context);
    while (eth_net.running)
    {
        mg_mgr_poll(&eth_net.mgr, ETH_NET_POLL_MS);
    }
    return 0;
}

/* usb_bridge data callback for the Eth target in "ip" mode: feed USB-origin frames into mongoose,
 * ignore anything else (there is no device side in App mode -- from is always UsbBridgePortUsb). */
static void echo_on_eth_ip(UsbBridgePort from, const uint8_t* data, size_t len, void* context)
{
    UNUSED(context);
    if (from == UsbBridgePortUsb)
    {
        mg_tcpip_qwrite((void*) data, len, &eth_net.ifp);
    }
}

static void eth_net_start(void)
{
    memset(&eth_net, 0, sizeof(eth_net));
    mg_mgr_init(&eth_net.mgr);
    mg_log_set(MG_LL_ERROR);

    eth_net.driver.tx   = eth_net_tx;
    eth_net.driver.poll = eth_net_poll;
    eth_net.ifp.driver  = &eth_net.driver;
    // Deliberately NOT memcpy(eth_net.ifp.mac, tud_network_mac_address, ...): confirmed on real
    // hardware (2026-11-30) that the host's NCM interface ends up with that exact same MAC (macOS
    // mirrors the device's USB-descriptor MAC onto its own side of the virtual link -- there's no
    // separate "host MAC" negotiated anywhere in NCM/TinyUSB). With both ends sharing one MAC,
    // mongoose's ARP replies (mirroring the request's source MAC back as their destination, mg_l2_
    // getaddr()) go out with identical source and destination MAC -- which macOS's host stack then
    // silently drops as a self-loop, so ARP for the device's IP never resolves (confirmed: DHCP still
    // works, since that's broadcast and macOS's DHCP client doesn't apply this loop check). Using a
    // separate, made-up MAC here for mongoose's own L2/ARP identity -- distinct from whatever TinyUSB
    // advertises over the USB descriptor -- sidesteps this; the transport (tud_network_xmit/recv) never
    // validates the two match, it just shuttles whatever bytes usb_bridge_data_send()/mg_tcpip_qwrite()
    // give it.
    eth_net.ifp.mac[0] = 0x02;  // locally administered, unicast
    eth_net.ifp.mac[1] = 0x00;
    eth_net.ifp.mac[2] = 0x45;
    eth_net.ifp.mac[3] = 0x43;
    eth_net.ifp.mac[4] = 0x48;
    eth_net.ifp.mac[5] = 0x4f;
    eth_net.ifp.ip                 = parse_ipv4(USB_BRIDGE_ECHO_ETH_IP);
    eth_net.ifp.mask               = parse_ipv4(USB_BRIDGE_ECHO_ETH_NETMASK);
    eth_net.ifp.enable_dhcp_server = true;
    eth_net.ifp.enable_get_gateway = true;
    eth_net.ifp.recv_queue.size    = 4096;
    mg_tcpip_init(&eth_net.mgr, &eth_net.ifp);
    eth_net.active = true;

    eth_net.running     = true;
    eth_net.poll_thread = rhs_thread_alloc("EthEchoNet", ETH_NET_POLL_STACK_SIZE, eth_net_poll_thread, NULL);
    rhs_thread_start(eth_net.poll_thread);
}

/* Teardown is split in two, called from echo_stop() around usb_bridge_stop() -- freeing mongoose's
 * state here in one shot raced against the bridge worker thread, which can still be running
 * echo_on_eth_ip() -> mg_tcpip_qwrite() on &eth_net.ifp until usb_bridge_stop() actually joins it
 * (confirmed on real hardware: a heap_4.c corruption assert during this exact teardown window,
 * 2026-11-30 -- see TODO.md's "Eth (usb_bridge)" entry). Phase 1 (here) only stops our own poll
 * thread -- eth_net_tx()'s only caller -- so after this returns, nothing is driving mongoose
 * forward, but the ifp/mgr structs themselves are still intact in case the bridge worker thread is
 * mid-call into mg_tcpip_qwrite(). Phase 2 (eth_net_free(), called after usb_bridge_stop() has
 * joined that thread) actually frees them, once nothing can touch them from either side. */
static void eth_net_stop_poll(void)
{
    if (eth_net.poll_thread == NULL)
    {
        return;
    }
    eth_net.running = false;
    rhs_thread_join(eth_net.poll_thread);
    rhs_thread_free(eth_net.poll_thread);
    eth_net.poll_thread = NULL;
}

static void eth_net_free(void)
{
    if (!eth_net.active)
    {
        return;
    }
    // mg_mgr_free() -- not mg_tcpip_free() -- is the single entry point: mg_mgr_free() already calls
    // mg_tcpip_free(mgr->ifp) internally (mongoose.c). Calling both, as this did at first, double-
    // freed ifp.recv_queue.buf/ifp.tx.buf -- confirmed on real hardware (2026-11-30) as the actual
    // cause of the heap_4.c corruption assert chased through several wrong theories (thread
    // ordering, stack size) before finding this. usb_cdc_net.c sidesteps the whole question by never
    // calling either function and just free()ing its own separately-malloc'd ifp/mgr/driver directly
    // -- not an option here since eth_net's ifp/mgr/driver are plain struct members, not separate
    // allocations.
    mg_mgr_free(&eth_net.mgr);
    eth_net.active = false;
}

#endif  // defined(RHS_HAL_ETH) || defined(RHS_SERVICE_USB_CDC_NET)

/*********************************** CLI ************************************/

static void echo_stop(void)
{
#if defined(RHS_HAL_ETH) || defined(RHS_SERVICE_USB_CDC_NET)
    eth_net_stop_poll();  // stop driving mongoose forward (our own thread) first
#endif
    if (echo.bridge != NULL)
    {
        rhs_timer_stop(echo.timer);
        usb_bridge_stop(echo.bridge);  // joins the bridge worker: no more echo_on_eth_ip()/qwrite() after this
        echo.bridge = NULL;
    }
#if defined(RHS_HAL_ETH) || defined(RHS_SERVICE_USB_CDC_NET)
    eth_net_free();  // now safe: neither thread can touch eth_net.ifp/mgr any more
#endif
}

#if defined(RHS_HAL_ETH) || defined(RHS_SERVICE_USB_CDC_NET)

static void echo_start_eth_ip(void)
{
    echo_stop();
    UsbBridgeConfig cfg = {.target = UsbBridgeTargetEth, .mode = UsbBridgeModeApp, .baudrate = 0};
    const char* reason  = usb_bridge_check(&cfg);
    if (reason != NULL)
    {
        printf("error: eth ip: %s\r\n", reason);
        return;
    }
    echo.bridge = usb_bridge_start(&cfg);
    if (echo.bridge == NULL)
    {
        printf("error: not started\r\n");
        return;
    }
    // eth_net_start() first: it zero-inits eth_net wholesale (memset), including eth_net.active --
    // registering the data callback before that would open a window where a USB frame arriving
    // between the two calls reaches echo_on_eth_ip() -> mg_tcpip_qwrite() against a not-yet-
    // initialized (or, worse, a stale not-yet-memset) eth_net.ifp.
    eth_net_start();
    usb_bridge_set_data_callback(echo.bridge, echo_on_eth_ip, NULL);
    usb_bridge_set_open_callback(echo.bridge, echo_on_open, NULL);
    printf("started eth ip\r\n");
}

#endif  // defined(RHS_HAL_ETH) || defined(RHS_SERVICE_USB_CDC_NET)

static void echo_start(UsbBridgeTarget target, UsbBridgeMode mode)
{
    echo_stop();
    UsbBridgeConfig cfg = {
        .target   = target,
        .mode     = mode,
        .baudrate = target == UsbBridgeTargetCan ? 500000 : 9600,
    };
    const char* reason = usb_bridge_check(&cfg);
    if (reason != NULL)
    {
        printf("error: %s %s: %s\r\n", usb_bridge_target_name(target), usb_bridge_mode_name(mode), reason);
        return;
    }
    echo.bridge = usb_bridge_start(&cfg);
    if (echo.bridge == NULL)
    {
        printf("error: not started\r\n");
        return;
    }
    if (target == UsbBridgeTargetCan)
    {
        usb_bridge_set_can_callback(echo.bridge, echo_on_can, NULL);
    }
#if defined(RHS_HAL_ETH) || defined(RHS_SERVICE_USB_CDC_NET)
    else if (target == UsbBridgeTargetEth)
    {
        usb_bridge_set_data_callback(echo.bridge, echo_on_eth, NULL);
    }
#endif
    else
    {
        usb_bridge_set_data_callback(echo.bridge, echo_on_data, NULL);
    }
    usb_bridge_set_open_callback(echo.bridge, echo_on_open, NULL);
    printf("started %s %s\r\n", usb_bridge_target_name(target), usb_bridge_mode_name(mode));
}

static void echo_state(void)
{
    // Always printed, bridge running or not: lets a host test watch heap headroom across start/stop
    // cycles (relevant for "eth ip", the one mode here that mallocs a non-trivial amount -- mongoose's
    // mg_tcpip_if/recv_queue/DHCP lease table -- out of the same FreeRTOS heap pool everything else
    // shares; see TODO.md's "Eth (usb_bridge)" entry).
    printf("free heap: %lu, min free heap: %lu\r\n",
           (unsigned long) memmgr_get_free_heap(),
           (unsigned long) memmgr_get_minimum_free_heap());

    if (echo.bridge == NULL)
    {
        printf("stopped\r\n");
        return;
    }
    UsbBridgeConfig cfg;
    UsbBridgeState  st;
    usb_bridge_get_config(echo.bridge, &cfg);
    usb_bridge_get_state(echo.bridge, &st);
    printf("open: %d, baudrate: %lu, usb rx: %lu, tx: %lu, tx drops: %lu, app rx: %lu, tx: %lu\r\n",
           st.open,
           (unsigned long) st.baudrate,
           (unsigned long) st.usb_rx,
           (unsigned long) st.usb_tx,
           (unsigned long) st.usb_tx_drops,
           (unsigned long) st.app_rx,
           (unsigned long) st.app_tx);
    if (cfg.target == UsbBridgeTargetEth)
    {
        // device_rx/device_tx(_errors) only mean anything for Bridge/BridgeApp (the device/MAC half) --
        // link printed here too so a host test can poll "is the real link up yet" instead of guessing a
        // fixed settle time (usb_bridge_eth_link_up()'s own comment has the real-hardware numbers).
        printf("device rx: %lu, tx: %lu, tx errors: %lu, link: %d\r\n",
               (unsigned long) st.device_rx,
               (unsigned long) st.device_tx,
               (unsigned long) st.device_tx_errors,
               usb_bridge_eth_link_up(echo.bridge));
    }
}

static void echo_cli(char* args, void* context)
{
    UNUSED(context);
    if (args == NULL)
    {
        printf("usb_bridge_echo can|rs232|rs485|rs422"
#if defined(RHS_HAL_ETH) || defined(RHS_SERVICE_USB_CDC_NET)
               "|eth|eth ip|eth both"
#endif
               "|can both|rs232 both|rs485 both|rs422 both|"
               "stop|state|burst <n>\r\n");
    }
    else if (strcmp(args, "can") == 0)
    {
        echo_start(UsbBridgeTargetCan, UsbBridgeModeApp);
    }
    else if (strcmp(args, "can both") == 0)
    {
        echo_start(UsbBridgeTargetCan, UsbBridgeModeBridgeApp);
    }
#if defined(RHS_HAL_ETH) || defined(RHS_SERVICE_USB_CDC_NET)
    else if (strcmp(args, "eth") == 0)
    {
        echo_start(UsbBridgeTargetEth, UsbBridgeModeApp);
    }
    else if (strcmp(args, "eth both") == 0)
    {
        echo_start(UsbBridgeTargetEth, UsbBridgeModeBridgeApp);
    }
    else if (strcmp(args, "eth ip") == 0)
    {
        echo_start_eth_ip();
    }
#endif
    else if (strcmp(args, "rs232") == 0)
    {
        echo_start(UsbBridgeTargetRs232, UsbBridgeModeApp);
    }
    else if (strcmp(args, "rs485") == 0)
    {
        echo_start(UsbBridgeTargetRs485, UsbBridgeModeApp);
    }
    else if (strcmp(args, "rs422") == 0)
    {
        echo_start(UsbBridgeTargetRs422, UsbBridgeModeApp);
    }
    else if (strcmp(args, "rs232 both") == 0)
    {
        echo_start(UsbBridgeTargetRs232, UsbBridgeModeBridgeApp);
    }
    else if (strcmp(args, "rs485 both") == 0)
    {
        echo_start(UsbBridgeTargetRs485, UsbBridgeModeBridgeApp);
    }
    else if (strcmp(args, "rs422 both") == 0)
    {
        echo_start(UsbBridgeTargetRs422, UsbBridgeModeBridgeApp);
    }
    else if (strcmp(args, "stop") == 0)
    {
        echo_stop();
        printf("stopped\r\n");
    }
    else if (strcmp(args, "state") == 0)
    {
        echo_state();
    }
    else if (strncmp(args, "burst ", 6) == 0 && echo.bridge != NULL)
    {
        UsbBridgeConfig cfg;
        usb_bridge_get_config(echo.bridge, &cfg);
        if (cfg.target == UsbBridgeTargetCan)
        {
            printf("error: burst is for rs232/rs485/rs422/eth\r\n");
            return;
        }
        uint32_t count = (uint32_t) atoi(&args[6]);
#if defined(RHS_HAL_ETH) || defined(RHS_SERVICE_USB_CDC_NET)
        if (cfg.target == UsbBridgeTargetEth)
        {
            // `burst <n> device`: aim the burst at the device/MAC port instead of USB -- the only
            // app-initiated way for a frame to reach the wire (Both), and the negative path for App
            // (usb_bridge.h: "Sending to UsbBridgePortDevice in UsbBridgeModeApp fails").
            bool to_device = strstr(args, " device") != NULL;
            if (!echo_eth_burst(count, to_device ? UsbBridgePortDevice : UsbBridgePortUsb))
            {
                return;  // failure already reported -- no misleading "sent N" after it
            }
        }
        else
#endif
        {
            echo_data_burst(count);
        }
        printf("sent %lu\r\n", (unsigned long) count);
    }
    else
    {
        printf("error: unknown command\r\n");
    }
}

void usb_bridge_echo_start_up(void)
{
    echo.timer = rhs_timer_alloc(echo_periodic, RHSTimerTypePeriodic, NULL);

    Cli* cli = rhs_record_open(RECORD_CLI);
    cli_add_command(cli, "usb_bridge_echo", echo_cli, NULL);
    rhs_record_close(RECORD_CLI);
}
