#include <stdlib.h>
#include <string.h>
#include "rhs.h"
#include "rhs_hal.h"
#include "rhs_hal_serial.h"
#include "cli.h"

/**
 * @file serial_hal_test.c
 * @brief CLI harness for rhs_hal_serial (RS232/RS485/RS422)
 *
 * CLI harness exercising rhs_hal_serial (RS232/RS485/RS422) directly against the bench's
 * [iface.rs232]/[iface.rs485]/[iface.rs422] external adapters -- one PLC at a time, same as
 * can_hal_test/user_tests/can_hal_test.
 *
 * Available CLI commands:
 *   serial_hal init <rs232|rs485|rs422> <baud>   - rhs_hal_serial_init() + start async rx
 *   serial_hal deinit <rs232|rs485|rs422>        - rhs_hal_serial_deinit()
 *   serial_hal tx <rs232|rs485|rs422> <hex bytes> - rhs_hal_serial_tx() (even-length hex, no spaces)
 *   serial_hal rx <rs232|rs485|rs422>            - print bytes received since the last `rx` call
 *   serial_hal stat <rs232|rs485|rs422>          - print idle/overrun/noise/frame-error event counts
 *   serial_hal dma_tx <rs232|rs485|rs422> <hex bytes>   - rhs_hal_serial_async_tx_dma_start(), waits for completion
 *   serial_hal dma_tx_start <rs232|rs485|rs422> <hex bytes> - same, but returns immediately without waiting
 *   serial_hal dma_rx_start <rs232|rs485|rs422>  - rhs_hal_serial_async_rx_dma_start() into an internal ring buffer
 *   serial_hal dma_rx <rs232|rs485|rs422>        - rhs_hal_serial_dma_rx(): pull+print bytes collected since last call
 *   serial_hal dma_rx_crc <rs232|rs485|rs422>    - pull all bytes collected since last call, folding them into a
 *                                                 running CRC32 instead of printing them -- for HIL tests moving
 *                                                 enough volume that transferring every byte as hex over RTT would
 *                                                 itself become the bottleneck/failure point, not the UART.
 *   serial_hal framing <rs232|rs485|rs422> <databits> <N|E|O> <stopbits>
 *                                                 - rhs_hal_serial_configure_framing()
 *   serial_hal ?                                   - help
 */

#define SERIAL_HAL_TEST_RX_QUEUE_LEN 64
#define SERIAL_HAL_TEST_DMA_RX_BUFFER_SIZE 256u

typedef struct
{
    bool             running;
    RHSHalSerial*    handle;
    RHSMessageQueue* rx_queue; /**< uint8_t, filled from serial_hal_test_rx_isr() */
    uint32_t         idle_events;
    uint32_t         overrun_events;
    uint32_t         noise_events;
    uint32_t         frame_error_events;
    uint32_t         rx_queue_drops;

    bool    dma_tx_configured;
    bool    dma_tx_done;
    bool    dma_rx_configured;
    uint8_t dma_rx_buffer[SERIAL_HAL_TEST_DMA_RX_BUFFER_SIZE];
    uint32_t dma_rx_crc;   /**< running CRC32 (zlib/IEEE 802.3 polynomial) of DMA RX bytes pulled
                                 via `dma_rx_crc`, since the last dma_rx_start */
    uint32_t dma_rx_count; /**< total bytes folded into dma_rx_crc so far */
} SerialHalTestChannel;

typedef enum
{
    SerialHalTestChannelRS232,
    SerialHalTestChannelRS485,
    SerialHalTestChannelRS422,
    SerialHalTestChannelMax,
} SerialHalTestChannelId;

static SerialHalTestChannel serial_hal_test[SerialHalTestChannelMax];

static bool parse_channel(const char* s, SerialHalTestChannelId* out)
{
    if (s == NULL)
    {
        return false;
    }
    if (strcmp(s, "rs232") == 0)
    {
        *out = SerialHalTestChannelRS232;
        return true;
    }
    if (strcmp(s, "rs485") == 0)
    {
        *out = SerialHalTestChannelRS485;
        return true;
    }
    if (strcmp(s, "rs422") == 0)
    {
        *out = SerialHalTestChannelRS422;
        return true;
    }
    return false;
}

static RHSHalSerialId channel_to_hal_id(SerialHalTestChannelId channel)
{
    switch (channel)
    {
    case SerialHalTestChannelRS232:
        return RHSHalSerialIdRS232;
    case SerialHalTestChannelRS485:
        return RHSHalSerialIdRS485;
    case SerialHalTestChannelRS422:
        return RHSHalSerialIdRS422;
    default:
        rhs_crash("bad channel");
    }
}

static void serial_hal_test_rx_isr(RHSHalSerial* handle, RHSHalSerialRxEvent event, void* context)
{
    SerialHalTestChannel* channel = (SerialHalTestChannel*) context;

    if (event & RHSHalSerialRxEventIdle)
    {
        channel->idle_events++;
    }
    if (event & RHSHalSerialRxEventOverrunError)
    {
        channel->overrun_events++;
    }
    if (event & RHSHalSerialRxEventNoiseError)
    {
        channel->noise_events++;
    }
    if (event & RHSHalSerialRxEventFrameError)
    {
        channel->frame_error_events++;
    }
    if (event & RHSHalSerialRxEventData)
    {
        uint8_t byte = rhs_hal_serial_async_rx(handle);
        if (rhs_message_queue_put(channel->rx_queue, &byte, 0) != RHSStatusOk)
        {
            channel->rx_queue_drops++;
        }
    }
}

static void serial_hal_test_dma_tx_isr(RHSHalSerial* handle, void* context)
{
    UNUSED(handle);
    SerialHalTestChannel* channel = (SerialHalTestChannel*) context;
    channel->dma_tx_done          = true;
}

static void serial_hal_test_dma_rx_isr(RHSHalSerial* handle, RHSHalSerialRxEvent event, uint16_t data_len, void* context)
{
    UNUSED(handle);
    UNUSED(data_len);
    SerialHalTestChannel* channel = (SerialHalTestChannel*) context;
    /* Mirrors serial_hal_test_rx_isr's counters -- the underlying event bitmask carries the
     * same bits regardless of which callback rhs_hal_serial routes it to, so `serial_hal stat`
     * should mean the same thing whether the channel is in byte or DMA RX mode. */
    if (event & RHSHalSerialRxEventIdle)
    {
        channel->idle_events++;
    }
    if (event & RHSHalSerialRxEventOverrunError)
    {
        channel->overrun_events++;
    }
    if (event & RHSHalSerialRxEventNoiseError)
    {
        channel->noise_events++;
    }
    if (event & RHSHalSerialRxEventFrameError)
    {
        channel->frame_error_events++;
    }
    /* Actual bytes are pulled on demand by `serial_hal dma_rx`/`dma_rx_crc` via
     * rhs_hal_serial_dma_rx() -- this callback only needs to exist to satisfy the
     * registration, same as how a real consumer would just use it to know "something is
     * ready" without necessarily acting on data_len here. */
}

/** Standard CRC32 (zlib/IEEE 802.3 polynomial 0xEDB88320), bit-by-bit -- no 1KB lookup table,
 * this runs over a handful of KB per HIL test run at most, not a hot path. Callable
 * incrementally exactly like zlib.crc32(data, crc): pass the previous return value back in as
 * `crc` (0 for the first chunk) to fold in more data, matching what the Python test side
 * computes over the same bytes with zlib.crc32() for comparison. */
static uint32_t crc32_update(uint32_t crc, const uint8_t* data, size_t len)
{
    crc = ~crc;
    for (size_t i = 0; i < len; i++)
    {
        crc ^= data[i];
        for (int bit = 0; bit < 8; bit++)
        {
            crc = (crc & 1u) ? ((crc >> 1) ^ 0xEDB88320u) : (crc >> 1);
        }
    }
    return ~crc;
}

static bool parse_hex_nibble(char c, uint8_t* out)
{
    if (c >= '0' && c <= '9')
    {
        *out = (uint8_t) (c - '0');
    }
    else if (c >= 'a' && c <= 'f')
    {
        *out = (uint8_t) (c - 'a' + 10);
    }
    else if (c >= 'A' && c <= 'F')
    {
        *out = (uint8_t) (c - 'A' + 10);
    }
    else
    {
        return false;
    }
    return true;
}

static bool parse_hex_byte(const char* s, uint8_t* out)
{
    uint8_t hi, lo;
    if (!parse_hex_nibble(s[0], &hi) || !parse_hex_nibble(s[1], &lo))
    {
        return false;
    }
    *out = (uint8_t) ((hi << 4) | lo);
    return true;
}

static void cmd_init(char* args)
{
    char* channel_str = strtok(args, " ");
    char* baud_str    = strtok(NULL, " ");

    SerialHalTestChannelId channel;
    if (!parse_channel(channel_str, &channel))
    {
        printf("usage: serial_hal init <rs232|rs485|rs422> <baud>\r\n");
        return;
    }
    char*         end  = NULL;
    unsigned long baud = baud_str ? strtoul(baud_str, &end, 10) : 0;
    if (baud_str == NULL || end == baud_str || baud == 0)
    {
        printf("bad baud: %s\r\n", baud_str);
        return;
    }

    SerialHalTestChannel* c = &serial_hal_test[channel];
    if (c->running)
    {
        rhs_hal_serial_deinit(c->handle);
        c->running = false;
    }

    c->handle = rhs_hal_serial_init(channel_to_hal_id(channel), (uint32_t) baud);
    if (c->handle == NULL)
    {
        printf("init failed\r\n");
        return;
    }
    rhs_message_queue_reset(c->rx_queue);
    c->idle_events = c->overrun_events = c->noise_events = c->frame_error_events = c->rx_queue_drops = 0;
    c->dma_tx_configured = c->dma_tx_done = c->dma_rx_configured = false;
    c->dma_rx_crc = c->dma_rx_count = 0;
    rhs_hal_serial_async_rx_start(c->handle, serial_hal_test_rx_isr, c);
    c->running = true;
    printf("started\r\n");
}

static void cmd_deinit(char* args)
{
    SerialHalTestChannelId channel;
    if (!parse_channel(strtok(args, " "), &channel))
    {
        printf("usage: serial_hal deinit <rs232|rs485|rs422>\r\n");
        return;
    }
    SerialHalTestChannel* c = &serial_hal_test[channel];
    if (!c->running)
    {
        printf("not running\r\n");
        return;
    }
    rhs_hal_serial_deinit(c->handle);
    c->running = false;
    printf("stopped\r\n");
}

static void cmd_tx(char* args)
{
    char* channel_str = strtok(args, " ");
    char* data_str    = strtok(NULL, " ");

    SerialHalTestChannelId channel;
    if (!parse_channel(channel_str, &channel))
    {
        printf("usage: serial_hal tx <rs232|rs485|rs422> <hex bytes>\r\n");
        return;
    }
    SerialHalTestChannel* c = &serial_hal_test[channel];
    if (!c->running)
    {
        printf("not running\r\n");
        return;
    }

    size_t data_len = data_str ? strlen(data_str) : 0;
    if (data_len == 0 || data_len % 2 != 0 || data_len / 2 > 255)
    {
        printf("bad data: %s\r\n", data_str);
        return;
    }

    uint8_t buffer[255];
    uint8_t len = (uint8_t) (data_len / 2);
    for (uint8_t i = 0; i < len; i++)
    {
        if (!parse_hex_byte(data_str + i * 2, &buffer[i]))
        {
            printf("bad data: %s\r\n", data_str);
            return;
        }
    }

    printf(rhs_hal_serial_tx(c->handle, buffer, len) ? "tx sent\r\n" : "tx timeout\r\n");
}

static void cmd_rx(char* args)
{
    SerialHalTestChannelId channel;
    if (!parse_channel(strtok(args, " "), &channel))
    {
        printf("usage: serial_hal rx <rs232|rs485|rs422>\r\n");
        return;
    }
    SerialHalTestChannel* c = &serial_hal_test[channel];
    if (!c->running)
    {
        printf("not running\r\n");
        return;
    }

    uint8_t byte;
    bool    any = false;
    printf("data=");
    while (rhs_message_queue_get(c->rx_queue, &byte, 0) == RHSStatusOk)
    {
        printf("%02x", byte);
        any = true;
    }
    if (!any)
    {
        printf("(none)");
    }
    printf("\r\n");
}

static void cmd_stat(char* args)
{
    SerialHalTestChannelId channel;
    if (!parse_channel(strtok(args, " "), &channel))
    {
        printf("usage: serial_hal stat <rs232|rs485|rs422>\r\n");
        return;
    }
    SerialHalTestChannel* c = &serial_hal_test[channel];
    printf("idle=%lu overrun=%lu noise=%lu frame_err=%lu rx_drops=%lu\r\n",
           (unsigned long) c->idle_events,
           (unsigned long) c->overrun_events,
           (unsigned long) c->noise_events,
           (unsigned long) c->frame_error_events,
           (unsigned long) c->rx_queue_drops);
    /* Same "END" sentinel as cmd_dma_rx(), for the same reason: rhs_hal_serial's own RX ISR
     * RHS_LOG_E()s on FrameError/NoiseError/OverrunError, asynchronously, from interrupt
     * context -- confirmed on hardware that one of those lines can land in the RTT buffer
     * right as a host-side "quiet period means done" read loop is watching, satisfying it
     * before this line has even been printed. A host that waits for "END" explicitly instead
     * keeps reading straight through any such stray log line without being fooled by it. */
    printf("END\r\n");
}

static void cmd_dma_tx(char* args)
{
    char* channel_str = strtok(args, " ");
    char* data_str    = strtok(NULL, " ");

    SerialHalTestChannelId channel;
    if (!parse_channel(channel_str, &channel))
    {
        printf("usage: serial_hal dma_tx <rs232|rs485|rs422> <hex bytes>\r\n");
        return;
    }
    SerialHalTestChannel* c = &serial_hal_test[channel];
    if (!c->running)
    {
        printf("not running\r\n");
        return;
    }

    size_t data_len = data_str ? strlen(data_str) : 0;
    if (data_len == 0 || data_len % 2 != 0 || data_len / 2 > 255)
    {
        printf("bad data: %s\r\n", data_str);
        return;
    }
    static uint8_t buffer[255]; /* static: must outlive this function while DMA reads it */
    uint8_t        len = (uint8_t) (data_len / 2);
    for (uint8_t i = 0; i < len; i++)
    {
        if (!parse_hex_byte(data_str + i * 2, &buffer[i]))
        {
            printf("bad data: %s\r\n", data_str);
            return;
        }
    }

    if (!c->dma_tx_configured)
    {
        rhs_hal_serial_async_tx_dma_configure(c->handle, serial_hal_test_dma_tx_isr, c);
        c->dma_tx_configured = true;
    }
    c->dma_tx_done = false;
    rhs_hal_serial_async_tx_dma_start(c->handle, buffer, len);

    uint32_t deadline = rhs_get_tick() + 1000u;
    while (!c->dma_tx_done && (int32_t) (rhs_get_tick() - deadline) < 0)
        ;
    printf(c->dma_tx_done ? "dma tx done\r\n" : "dma tx timeout\r\n");
}

static void cmd_dma_tx_start(char* args)
{
    /* Non-blocking twin of cmd_dma_tx(): starts the transfer and returns immediately instead
     * of busy-waiting for completion. Exists so a HIL test can race `deinit` against a DMA TX
     * that is still genuinely in flight (bug #9's regression coverage) -- cmd_dma_tx always
     * waits for its own transfer to finish first, so nothing could ever reach the CLI's next
     * command while one was still active. */
    char* channel_str = strtok(args, " ");
    char* data_str    = strtok(NULL, " ");

    SerialHalTestChannelId channel;
    if (!parse_channel(channel_str, &channel))
    {
        printf("usage: serial_hal dma_tx_start <rs232|rs485|rs422> <hex bytes>\r\n");
        return;
    }
    SerialHalTestChannel* c = &serial_hal_test[channel];
    if (!c->running)
    {
        printf("not running\r\n");
        return;
    }

    size_t data_len = data_str ? strlen(data_str) : 0;
    if (data_len == 0 || data_len % 2 != 0 || data_len / 2 > 255)
    {
        printf("bad data: %s\r\n", data_str);
        return;
    }
    static uint8_t buffer[255]; /* static: must outlive this function while DMA reads it */
    uint8_t        len = (uint8_t) (data_len / 2);
    for (uint8_t i = 0; i < len; i++)
    {
        if (!parse_hex_byte(data_str + i * 2, &buffer[i]))
        {
            printf("bad data: %s\r\n", data_str);
            return;
        }
    }

    if (!c->dma_tx_configured)
    {
        rhs_hal_serial_async_tx_dma_configure(c->handle, serial_hal_test_dma_tx_isr, c);
        c->dma_tx_configured = true;
    }
    c->dma_tx_done = false;
    rhs_hal_serial_async_tx_dma_start(c->handle, buffer, len);
    printf("dma tx started\r\n");
}

static void cmd_dma_rx_start(char* args)
{
    SerialHalTestChannelId channel;
    if (!parse_channel(strtok(args, " "), &channel))
    {
        printf("usage: serial_hal dma_rx_start <rs232|rs485|rs422>\r\n");
        return;
    }
    SerialHalTestChannel* c = &serial_hal_test[channel];
    if (!c->running)
    {
        printf("not running\r\n");
        return;
    }

    if (!c->dma_rx_configured)
    {
        rhs_hal_serial_async_rx_dma_configure(c->handle, serial_hal_test_dma_rx_isr, c);
        c->dma_rx_configured = true;
    }
    c->dma_rx_crc   = 0;
    c->dma_rx_count = 0;
    rhs_hal_serial_async_rx_dma_start(c->handle, c->dma_rx_buffer, sizeof(c->dma_rx_buffer));
    printf("dma rx started\r\n");
}

static void cmd_dma_rx(char* args)
{
    SerialHalTestChannelId channel;
    if (!parse_channel(strtok(args, " "), &channel))
    {
        printf("usage: serial_hal dma_rx <rs232|rs485|rs422>\r\n");
        return;
    }
    SerialHalTestChannel* c = &serial_hal_test[channel];
    if (!c->running)
    {
        printf("not running\r\n");
        return;
    }

    uint8_t buffer[64];
    size_t  copied;
    printf("data=");
    while ((copied = rhs_hal_serial_dma_rx(c->handle, buffer, sizeof(buffer))) > 0)
    {
        for (size_t i = 0; i < copied; i++)
        {
            printf("%02x", buffer[i]);
        }
        if (copied < sizeof(buffer))
        {
            break;
        }
    }
    /* Distinct end-of-response marker: a large hex dump (many KB on a sustained-volume HIL
     * test) can take long enough to drain through RTT that a bare trailing "\r\n" alone looks
     * identical to a normal inter-byte pause to a host-side "quiet period means done" read
     * loop -- it can plausibly stop reading before this printf() has actually finished,
     * truncating the dump. "END" is unambiguous and lets the host side wait for it
     * explicitly instead of guessing from silence. */
    printf("\r\nEND\r\n");
}

static void cmd_dma_rx_crc(char* args)
{
    SerialHalTestChannelId channel;
    if (!parse_channel(strtok(args, " "), &channel))
    {
        printf("usage: serial_hal dma_rx_crc <rs232|rs485|rs422>\r\n");
        return;
    }
    SerialHalTestChannel* c = &serial_hal_test[channel];
    if (!c->running)
    {
        printf("not running\r\n");
        return;
    }

    uint8_t buffer[64];
    size_t  copied;
    while ((copied = rhs_hal_serial_dma_rx(c->handle, buffer, sizeof(buffer))) > 0)
    {
        c->dma_rx_crc    = crc32_update(c->dma_rx_crc, buffer, copied);
        c->dma_rx_count += (uint32_t) copied;
        if (copied < sizeof(buffer))
        {
            break;
        }
    }
    printf("crc=%08lx count=%lu\r\n", (unsigned long) c->dma_rx_crc, (unsigned long) c->dma_rx_count);
}

static bool parse_data_bits(const char* s, RHSHalSerialDataBits* out)
{
    if (s == NULL || s[1] != '\0')
        return false;
    switch (s[0])
    {
    case '7':
        *out = RHSHalSerialDataBits7;
        return true;
    case '8':
        *out = RHSHalSerialDataBits8;
        return true;
    case '9':
        *out = RHSHalSerialDataBits9;
        return true;
    default:
        return false;
    }
}

static bool parse_parity(const char* s, RHSHalSerialParity* out)
{
    if (s == NULL || s[1] != '\0')
        return false;
    switch (s[0])
    {
    case 'N':
    case 'n':
        *out = RHSHalSerialParityNone;
        return true;
    case 'E':
    case 'e':
        *out = RHSHalSerialParityEven;
        return true;
    case 'O':
    case 'o':
        *out = RHSHalSerialParityOdd;
        return true;
    default:
        return false;
    }
}

static bool parse_stop_bits(const char* s, RHSHalSerialStopBits* out)
{
    if (s == NULL || s[1] != '\0')
        return false;
    switch (s[0])
    {
    case '1':
        *out = RHSHalSerialStopBits1;
        return true;
    case '2':
        *out = RHSHalSerialStopBits2;
        return true;
    default:
        return false;
    }
}

static void cmd_framing(char* args)
{
    char* channel_str = strtok(args, " ");
    char* bits_str     = strtok(NULL, " ");
    char* parity_str    = strtok(NULL, " ");
    char* stop_str       = strtok(NULL, " ");

    SerialHalTestChannelId channel;
    RHSHalSerialDataBits   data_bits;
    RHSHalSerialParity     parity;
    RHSHalSerialStopBits   stop_bits;
    if (!parse_channel(channel_str, &channel) || !parse_data_bits(bits_str, &data_bits) ||
        !parse_parity(parity_str, &parity) || !parse_stop_bits(stop_str, &stop_bits))
    {
        printf("usage: serial_hal framing <rs232|rs485|rs422> <7|8|9> <N|E|O> <1|2>\r\n");
        return;
    }
    SerialHalTestChannel* c = &serial_hal_test[channel];
    if (!c->running)
    {
        printf("not running\r\n");
        return;
    }
    /* rhs_hal_serial_configure_framing() rhs_assert()s (crashes the whole board) on these two
     * combinations -- see its own doc comment for why they're meaningless on this family (9
     * data bits leaves no room for a parity bit; 7 is only meaningful WITH parity). Reject
     * them here with a clean CLI error instead of letting a HIL test's bad input take the
     * board down. */
    if (data_bits == RHSHalSerialDataBits9 && parity != RHSHalSerialParityNone)
    {
        printf("bad framing: 9 data bits leaves no room for a parity bit\r\n");
        return;
    }
    if (data_bits == RHSHalSerialDataBits7 && parity == RHSHalSerialParityNone)
    {
        printf("bad framing: 7 data bits is only meaningful with parity enabled\r\n");
        return;
    }
    rhs_hal_serial_configure_framing(c->handle, data_bits, parity, stop_bits);
    printf("framing set\r\n");
}

static void cmd_help(void)
{
    printf("Serial HAL test commands:\r\n");
    printf("  serial_hal init <rs232|rs485|rs422> <baud>    - start channel\r\n");
    printf("  serial_hal deinit <rs232|rs485|rs422>         - stop channel\r\n");
    printf("  serial_hal tx <rs232|rs485|rs422> <hex bytes>  - transmit\r\n");
    printf("  serial_hal rx <rs232|rs485|rs422>              - print bytes received since last rx\r\n");
    printf("  serial_hal stat <rs232|rs485|rs422>            - print error event counters\r\n");
    printf("  serial_hal dma_tx <rs232|rs485|rs422> <hex bytes>      - DMA transmit\r\n");
    printf("  serial_hal dma_tx_start <rs232|rs485|rs422> <hex bytes> - DMA transmit, returns immediately\r\n");
    printf("  serial_hal dma_rx_start <rs232|rs485|rs422>            - start DMA receive\r\n");
    printf("  serial_hal dma_rx <rs232|rs485|rs422>                  - pull DMA-received bytes\r\n");
    printf("  serial_hal dma_rx_crc <rs232|rs485|rs422>              - pull DMA-received bytes into a running CRC32\r\n");
    printf("  serial_hal framing <rs232|rs485|rs422> <7|8|9> <N|E|O> <1|2> - configure framing\r\n");
    printf("  serial_hal ?                              - this help\r\n");
}

static void serial_hal_test_command(char* args, void* context)
{
    UNUSED(context);

    if (args == NULL || strcmp(args, "?") == 0 || strcmp(args, "help") == 0)
    {
        cmd_help();
        return;
    }

    char* space = strchr(args, ' ');
    char* rest  = NULL;
    if (space != NULL)
    {
        *space = '\0';
        rest   = space + 1;
    }
    char* cmd = args;

    if (strcmp(cmd, "init") == 0)
    {
        cmd_init(rest);
    }
    else if (strcmp(cmd, "deinit") == 0)
    {
        cmd_deinit(rest);
    }
    else if (strcmp(cmd, "tx") == 0)
    {
        cmd_tx(rest);
    }
    else if (strcmp(cmd, "rx") == 0)
    {
        cmd_rx(rest);
    }
    else if (strcmp(cmd, "stat") == 0)
    {
        cmd_stat(rest);
    }
    else if (strcmp(cmd, "dma_tx") == 0)
    {
        cmd_dma_tx(rest);
    }
    else if (strcmp(cmd, "dma_tx_start") == 0)
    {
        cmd_dma_tx_start(rest);
    }
    else if (strcmp(cmd, "dma_rx_start") == 0)
    {
        cmd_dma_rx_start(rest);
    }
    else if (strcmp(cmd, "dma_rx") == 0)
    {
        cmd_dma_rx(rest);
    }
    else if (strcmp(cmd, "dma_rx_crc") == 0)
    {
        cmd_dma_rx_crc(rest);
    }
    else if (strcmp(cmd, "framing") == 0)
    {
        cmd_framing(rest);
    }
    else
    {
        printf("Unknown subcommand: %s\r\n", cmd);
        cmd_help();
    }
}

void rhs_serial_hal_test(void)
{
    for (size_t i = 0; i < SerialHalTestChannelMax; i++)
    {
        serial_hal_test[i].rx_queue = rhs_message_queue_alloc(SERIAL_HAL_TEST_RX_QUEUE_LEN, sizeof(uint8_t));
    }

    Cli* cli = rhs_record_open(RECORD_CLI);
    cli_add_command(cli, "serial_hal", serial_hal_test_command, NULL);
    rhs_record_close(RECORD_CLI);
}
