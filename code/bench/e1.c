#include <string.h>
#include "bench.h"

enum { BEFORE_STAGE = 1, BEFORE_READ, AFTER_READ };
static bench_t bench;
static work_t old_work, new_work;
static _Alignas(64) uint8_t arena[3 * FRAME];

#ifdef VIRTUAL_DMA
static volatile uint32_t *const dma = (volatile uint32_t *)0x70000000;
static void register_dma(uint8_t *dst, const uint8_t *src, unsigned bytes)
{
    dma[0] = (uint32_t)(uintptr_t)src;
    dma[1] = (uint32_t)(uintptr_t)dst;
    dma[2] = bytes;
    dma[3] = 1;
}
static int fire_dma(void) { dma[3] = 2; return dma[4] == 1; }
static void stop_dma(void) { dma[3] = 3; }
static int dma_stopped(void) { return dma[4] == 2; }
#else
static uint8_t *destination;
static const uint8_t *source;
static unsigned length, device_state;
static void register_dma(uint8_t *dst, const uint8_t *src, unsigned bytes)
{ destination = dst; source = src; length = bytes; device_state = 0; }
static int fire_dma(void)
{
    if (device_state != 0 || length == 0) return 0;
    memcpy(destination, source, length);
    device_state = 1;
    return 1;
}
static void stop_dma(void) { device_state = 2; }
static int dma_stopped(void) { return device_state == 2; }
#endif

typedef struct {
    uint8_t *snapshot;
    e1_result_t *result;
} capture_t;

static int take_snapshot(void *user, const rt_ai_aeg_segment_t *seg, uint32_t epoch, uint32_t cookie)
{
    capture_t *c = user;
    rt_ai_job_t *job = bench.runtime.active_job[CPU];
    (void)seg; (void)epoch; (void)cookie;
    memcpy(c->snapshot, arena + job->lease.offset, FRAME);
    c->result->read_at = (uint32_t)rt_ai_port_now_us();
    return RT_AI_OK;
}

static int inject(e1_result_t *r, descriptor_t *d, uint32_t now)
{
    if (!fire_dma()) return -1;
    r->write_at = now;
    r->hit = r->old_offset + r->write_offset < r->new_offset + FRAME &&
        r->new_offset < r->old_offset + r->write_offset + r->write_size;
    r->stale_rejected = rt_ai_complete_isr(&bench.runtime, FAULT_B, d->epoch, d->cookie, RT_AI_OK) == RT_AI_ERR_STALE;
    return 0;
}

int run_e1(unsigned policy, unsigned reset, unsigned window, unsigned gap,
           unsigned write_size, unsigned confirm, unsigned offset, const uint8_t *old_frame,
           const uint8_t *new_frame, uint8_t *snapshot, e1_result_t *r)
{
    rt_ai_arena_lease_t blocker = {0};
    capture_t capture = {snapshot, r};
    rt_ai_runtime_t *rt = &bench.runtime;
    rt_ai_provider_t dma_provider = {.resource = FAULT_B, .submit = noop_submit, .cancel = noop_cancel, .reset = noop_reset};
    rt_ai_provider_t cpu_provider = {.resource = CPU, .submit = take_snapshot, .user = &capture};
    if (offset > FRAME || write_size > FRAME - offset) return 1;
    memset(r, 0, sizeof(*r));
    bench_init(&bench, (int)policy, arena, sizeof(arena));
    rt_ai_provider_register(rt, &dma_provider);
    rt_ai_provider_register(rt, &cpu_provider);
    if (gap && rt_ai_arena_lease(rt, FRAME, &blocker) != RT_AI_OK) return 2;
    if (submit(&bench, &old_work, FAULT_B, 14, 0, 1, 1000, 1, 0) != RT_AI_OK) return 3;
    bench_poll(&bench, 1);
    if (bench_bind(&bench, FAULT_B, &old_work.job)) return 4;
    descriptor_t *d = &bench.descriptors[FAULT_B];
    r->old_offset = (uint32_t)old_work.job.lease.offset;
    r->old_epoch = d->epoch;
    r->old_cookie = d->cookie;
    r->old_generation = d->generation;
    r->write_offset = offset;
    r->write_size = write_size;
    register_dma(arena + r->old_offset + offset, old_frame + offset, write_size);
    bench_poll(&bench, 20);
    r->retired_at = 20;
    int status;
    if (reset == 2) {
        status = rt_ai_complete_isr(rt, FAULT_B, d->epoch, d->cookie, RT_AI_OK);
        if (status != RT_AI_OK || old_work.job.state != RT_AI_JOB_COMPLETE) return 5;
        r->retired_at = 0;
    } else {
        status = reset ? rt_ai_reset_device(rt, FAULT_B) : rt_ai_cancel(&old_work.job);
        if (status != RT_AI_OK || old_work.job.state != (reset ? RT_AI_JOB_FAILED : RT_AI_JOB_CANCELLED)) return 5;
        if (policy == EAGER) r->release_at = 20;
    }
    rt_ai_arena_release(rt, &blocker);
    if (submit(&bench, &new_work, FAULT_B, 20, 30, 30, 1000, 2, 0) != RT_AI_OK) return 6;
    r->allocated_at = 30;
    r->new_offset = (uint32_t)new_work.job.lease.offset;
    r->new_generation = rt->lease_generation;
    bench_poll(&bench, 30);
    r->new_epoch = rt->epoch[FAULT_B];
    r->new_cookie = rt->active_cookie[FAULT_B];
    if (window == BEFORE_STAGE) {
        bench_poll(&bench, 35);
        if (inject(r, d, 35)) return 7;
    }
    bench_poll(&bench, 40);
    memcpy(arena + r->new_offset, new_frame, FRAME);
    r->staged_at = 40;
    if (window == BEFORE_READ) {
        bench_poll(&bench, 45);
        if (inject(r, d, 45)) return 8;
    }
    bench_poll(&bench, 50);
    if (rt_ai_complete_isr(rt, FAULT_B, r->new_epoch, r->new_cookie, RT_AI_OK) != RT_AI_OK) return 9;
    bench_poll(&bench, 50);
    if (r->read_at != 50) return 10;
    if (window == AFTER_READ) {
        bench_poll(&bench, 55);
        if (inject(r, d, 55)) return 11;
    }
    if (window == AFTER_READ)
        r->stale_rejected = r->stale_rejected &&
            rt_ai_complete_isr(rt, FAULT_B, d->epoch, d->cookie, RT_AI_OK) == RT_AI_ERR_STALE;
    r->resident_changed = memcmp(arena + r->new_offset, new_frame, FRAME) != 0;
    r->changed = memcmp(snapshot, new_frame, FRAME) != 0;
    r->source_fingerprint = fingerprint(new_frame, FRAME);
    r->read_fingerprint = fingerprint(snapshot, FRAME);
    if (confirm) {
        bench_poll(&bench, 65);
        stop_dma();
        d->done = dma_stopped();
        r->wrong_ack_rejected = bench_ack(&bench, FAULT_B, d->epoch, d->cookie, d->generation + 1) == RT_AI_ERR_STALE;
        int retained = d->retained.used;
        if (bench_ack(&bench, FAULT_B, d->epoch, d->cookie, d->generation) != RT_AI_OK) return 12;
        r->ack_at = 65;
        if (retained && !d->retained.used) r->release_at = 65;
    }
    r->retained = d->retained.used;
    bench_poll(&bench, 80);
    if (rt_ai_complete_isr(rt, CPU, rt->epoch[CPU], rt->active_cookie[CPU], RT_AI_OK) != RT_AI_OK) return 13;
    r->complete = new_work.job.state == RT_AI_JOB_COMPLETE;
    r->output_at = 80;
    return 0;
}
