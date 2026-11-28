/* White-box check for rhs_hal_can's internal bit-timing solver (rhs_hal_can_timing.h). The expected
 * prescaler/bs1/bs2/sjw values below were captured by compiling and running the pre-refactor
 * thirdparty/rcan/rcan_timing.c on a host machine for the peripheral clocks each PLC_TYPE's
 * SystemClock_Config() actually configures (BMPLC_XL 54MHz, BMPLC_M 36MHz, G0B1 16MHz) and the
 * bitrates the HIL suite (test_can_hal.py) exercises -- this is a before/after equivalence check
 * for the rcan -> rhs_hal_can port, not an independent derivation. */
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "rhs.h"
#include "cli.h"
#include "runit.h"
#include "rhs_hal_can_timing.h"

#define TAG "can_timing_test"

typedef struct
{
    const char* target;
    uint32_t    clock;
    uint32_t    baud;
    uint16_t    prescaler;
    uint32_t    bs1;
    uint32_t    bs2;
    uint32_t    sjw;
} TimingVector;

static const TimingVector vectors[] = {
    {"BMPLC_XL", 54000000, 125000, 27, 13, 2, 1},
    {"BMPLC_XL", 54000000, 250000, 18, 9, 2, 1},
    {"BMPLC_XL", 54000000, 500000, 9, 9, 2, 1},
    {"BMPLC_XL", 54000000, 1000000, 6, 7, 1, 1},
    {"BMPLC_M", 36000000, 125000, 18, 13, 2, 1},
    {"BMPLC_M", 36000000, 250000, 9, 13, 2, 1},
    {"BMPLC_M", 36000000, 500000, 6, 9, 2, 1},
    {"BMPLC_M", 36000000, 1000000, 4, 7, 1, 1},
    {"G0B1", 16000000, 125000, 8, 13, 2, 1},
    {"G0B1", 16000000, 250000, 4, 13, 2, 1},
    {"G0B1", 16000000, 500000, 2, 13, 2, 1},
    {"G0B1", 16000000, 1000000, 2, 6, 1, 1},
};

static void timing_vectors_test(void)
{
    for (size_t i = 0; i < sizeof(vectors) / sizeof(vectors[0]); i++)
    {
        const TimingVector* v = &vectors[i];
        RHSHalCANTiming      out = {0};

        bool ok = rhs_hal_can_calculate_timing(v->clock, v->baud, &out);
        runit_assert(ok);
        runit_assert(out.prescaler == v->prescaler);
        runit_assert(out.bs1 == v->bs1);
        runit_assert(out.bs2 == v->bs2);
        runit_assert(out.sjw == v->sjw);
    }
}

static void timing_rejects_invalid_input_test(void)
{
    RHSHalCANTiming out = {0};

    runit_assert(rhs_hal_can_calculate_timing(0, 500000, &out) == false);
    runit_assert(rhs_hal_can_calculate_timing(54000000, 0, &out) == false);
    runit_assert(rhs_hal_can_calculate_timing(54000000, 500, &out) == false);
}

static void can_timing_test(char* args, void* context)
{
    runit_counter_assert_passes   = 0;
    runit_counter_assert_failures = 0;

    timing_vectors_test();
    timing_rejects_invalid_input_test();

    runit_report();
}

void rhs_can_timing_test(void)
{
    Cli* cli = rhs_record_open(RECORD_CLI);
    cli_add_command(cli, "can_timing_test", can_timing_test, NULL);
    rhs_record_close(RECORD_CLI);
}
