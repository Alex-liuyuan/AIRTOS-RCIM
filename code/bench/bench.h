#ifndef INDUSTRIAL_BENCH_H
#define INDUSTRIAL_BENCH_H
#include "rt_ai_internal.h"

enum { FRAME = 224 * 224 * 3, CPU = 0, HEALTHY_DMA = 1, FAULT_A = 2, FAULT_B = 3 };
enum { EAGER, DOMAIN, LEASE, PAUSE, PARTITION };
typedef struct {
    rt_ai_job_t *job;
    rt_ai_arena_lease_t retained;
    uint32_t epoch, cookie, generation;
    uint32_t done;
    int stopped;
} descriptor_t;
typedef struct {
    rt_ai_runtime_t runtime;
    descriptor_t descriptors[RT_AI_MAX_RESOURCES];
    int policy;
} bench_t;
typedef struct {
    rt_ai_session_t session;
    rt_ai_job_t job;
} work_t;

void bench_init(bench_t *b, int policy, void *arena, size_t bytes);
void bench_clock(uint64_t now);
void bench_poll(bench_t *b, uint64_t now);
int bench_ack(bench_t *b, unsigned channel, uint32_t epoch, uint32_t cookie, uint32_t generation);
int bench_bind(bench_t *b, unsigned channel, rt_ai_job_t *job);
int submit(bench_t *b, work_t *work, unsigned channel, uint32_t dma_us, uint32_t cpu_us,
           uint64_t now, uint64_t deadline, unsigned id, int admission);
int noop_submit(void *user, const rt_ai_aeg_segment_t *seg, uint32_t epoch, uint32_t cookie);
int noop_cancel(void *user, uint32_t epoch, uint32_t cookie);
int noop_reset(void *user, uint32_t epoch);
uint32_t fingerprint(const uint8_t *buf, size_t bytes);

typedef struct {
    uint32_t retired_at, allocated_at, staged_at, write_at, read_at, ack_at, release_at;
    uint32_t old_offset, new_offset, old_epoch, old_cookie, old_generation;
    uint32_t new_epoch, new_cookie, new_generation, write_offset, write_size;
    uint32_t hit, changed, resident_changed, stale_rejected, wrong_ack_rejected, retained;
    uint32_t source_fingerprint, read_fingerprint, output_at, complete;
} e1_result_t;
int run_e1(unsigned policy, unsigned reset, unsigned window, unsigned gap,
           unsigned write_size, unsigned confirm, unsigned offset, const uint8_t *old_frame,
           const uint8_t *new_frame, uint8_t *snapshot, e1_result_t *result);
#endif
