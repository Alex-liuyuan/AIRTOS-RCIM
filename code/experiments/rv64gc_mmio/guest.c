#include <string.h>
#include "bench.h"

typedef struct {
    uint32_t params[7];
    uint8_t old_patch[4096];
    uint8_t image[FRAME];
} image_case_t;
static _Alignas(64) uint8_t old_frame[FRAME], new_frame[FRAME], snapshot[FRAME];

void guest_main(void)
{
    const uint32_t *count = (const uint32_t *)0x81000000;
    const image_case_t *cases = (const image_case_t *)(count + 1);
    uint32_t *output = (uint32_t *)0x80900000;
    output[0] = 0;
    output[1] = *count;
    for (unsigned i = 0; i < *count; ++i) {
        const uint32_t *p = cases[i].params;
        e1_result_t result;
        memcpy(old_frame + p[6], cases[i].old_patch, p[4]);
        memcpy(new_frame, cases[i].image, FRAME);
        unsigned status = run_e1(p[0], p[1], p[2], p[3], p[4], p[5], p[6],
                                 old_frame, new_frame, snapshot, &result);
        *output = 0;
        uint32_t *record = output + 2 + i * (1 + sizeof(result) / sizeof(uint32_t));
        record[0] = status;
        memcpy(record + 1, &result, sizeof(result));
    }
    output[0] = 0x49525453;
}
