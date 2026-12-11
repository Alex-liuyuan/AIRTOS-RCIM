#define _POSIX_C_SOURCE 200809L
#include <assert.h>
#include <inttypes.h>
#include <pthread.h>
#include <stdio.h>
#include <time.h>
#include "bench.h"
#include "rt_ai_internal.h"

static _Alignas(64) unsigned char arena[4 * FRAME];
static pthread_mutex_t runtime_lock = PTHREAD_MUTEX_INITIALIZER;
static uint64_t lock_wait, lock_held;

static uint64_t nanoseconds(void)
{
    struct timespec value;
    assert(clock_gettime(CLOCK_MONOTONIC_RAW, &value) == 0);
    return (uint64_t)value.tv_sec * 1000000000ULL + value.tv_nsec;
}

/* Override the fixture's no-op lock through executable symbol interposition. */
unsigned long rt_ai_port_lock(void)
{
    uint64_t start = nanoseconds();
    assert(pthread_mutex_lock(&runtime_lock) == 0);
    uint64_t acquired = nanoseconds();
    lock_wait += acquired - start;
    return acquired;
}

void rt_ai_port_unlock(unsigned long acquired)
{
    lock_held += nanoseconds() - acquired;
    assert(pthread_mutex_unlock(&runtime_lock) == 0);
}

static void register_providers(bench_t *bench)
{
    for (unsigned r = 0; r < RT_AI_MAX_RESOURCES; ++r) {
        rt_ai_provider_t provider = {
            .resource = r, .submit = noop_submit, .cancel = noop_cancel, .reset = noop_reset,
        };
        assert(rt_ai_provider_register(&bench->runtime, &provider) == RT_AI_OK);
    }
}

static void check_fragmentation(void)
{
    const size_t unit = 4096;
    bench_t bench;
    rt_ai_arena_lease_t blocks[4], candidate;
    bench_init(&bench, LEASE, arena, 10 * unit);
    size_t sizes[] = {3, 2, 3, 2};
    for (unsigned i = 0; i < 4; ++i) {
        assert(rt_ai_arena_lease(&bench.runtime, sizes[i] * unit, &blocks[i]) == RT_AI_OK);
    }
    /* Retain two disjoint 2-page extents and free the 3-page extents. */
    rt_ai_arena_release(&bench.runtime, &blocks[0]);
    rt_ai_arena_release(&bench.runtime, &blocks[2]);
    assert(rt_ai_arena_lease(&bench.runtime, 4 * unit, &candidate) == RT_AI_ERR_RESOURCE);
    rt_ai_arena_release(&bench.runtime, &blocks[1]);
    assert(rt_ai_arena_lease(&bench.runtime, 4 * unit, &candidate) == RT_AI_OK);
    assert(candidate.offset == 0 && blocks[3].used);
    fprintf(stderr, "FRAGMENTATION_VERIFIED free=24KiB largest=12KiB request=16KiB\n");
}

int main(void)
{
    check_fragmentation();
    puts("replicate,stale_check_ns,release_ns,admission_ns,admission_lock_wait_ns,admission_lock_held_ns");
    for (unsigned i = 0; i < 5500; ++i) {
        bench_t bench;
        work_t old[2], successor;
        bench_init(&bench, LEASE, arena, 2 * FRAME);
        register_providers(&bench);
        for (unsigned j = 0; j < 2; ++j) {
            assert(submit(&bench, &old[j], FAULT_A + j, 1, 0, 1, 1000, j + 1, 0) == RT_AI_OK);
        }
        bench_poll(&bench, 1);
        for (unsigned j = 0; j < 2; ++j) {
            assert(bench_bind(&bench, FAULT_A + j, &old[j].job) == 0);
            assert(rt_ai_cancel(&old[j].job) == RT_AI_OK);
        }
        descriptor_t *d = &bench.descriptors[FAULT_A];
        d->done = 1;
        uint64_t start = nanoseconds();
        assert(bench_ack(&bench, FAULT_A, d->epoch, d->cookie, d->generation + 1) == RT_AI_ERR_STALE);
        uint64_t checked = nanoseconds();
        assert(bench_ack(&bench, FAULT_A, d->epoch, d->cookie, d->generation) == RT_AI_OK);
        uint64_t released = nanoseconds();
        lock_wait = 0;
        lock_held = 0;
        int status = submit(&bench, &successor, HEALTHY_DMA, 5, 20, 10, 100, 3, 1);
        uint64_t admitted = nanoseconds();
        assert(status == RT_AI_OK && lock_wait && lock_held);
        if (i >= 500) {
            printf("%u,%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",%" PRIu64 "\n",
                   i - 500, checked - start, released - checked, admitted - released, lock_wait, lock_held);
        }
    }
}
