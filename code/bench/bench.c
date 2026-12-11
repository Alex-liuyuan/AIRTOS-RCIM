#include <string.h>
#include "bench.h"

static uint64_t logical_now;
static bench_t *active_bench;

unsigned long rt_ai_port_lock(void) { return 0; }
void rt_ai_port_unlock(unsigned long level) { (void)level; }
uint64_t rt_ai_port_now_us(void) { return logical_now; }

void bench_init(bench_t *b, int policy, void *arena, size_t bytes)
{
    memset(b, 0, sizeof(*b));
    active_bench = b;
    logical_now = 0;
    b->policy = policy;
    rt_ai_runtime_init(&b->runtime, arena, bytes);
}

void bench_clock(uint64_t now) { logical_now = now; }

void bench_poll(bench_t *b, uint64_t now)
{
    logical_now = now;
    rt_ai_poll(&b->runtime, now);
}

int bench_bind(bench_t *b, unsigned channel, rt_ai_job_t *job)
{
    rt_ai_runtime_t *rt = &b->runtime;
    if (rt->active_job[channel] != job || b->descriptors[channel].job != NULL) return -1;
    b->descriptors[channel] = (descriptor_t) {
        .job = job, .epoch = rt->epoch[channel], .cookie = rt->active_cookie[channel],
        .generation = rt->lease_generation,
    };
    return 0;
}

/* The experimental termination hook transfers the live arena entry to its
 * outstanding descriptor. A completed or ordinary job uses the original path. */
void bench_release_job(rt_ai_runtime_t *rt, rt_ai_job_t *job)
{
    if (active_bench != NULL && rt == &active_bench->runtime && active_bench->policy != EAGER) {
        for (unsigned channel = FAULT_A; channel <= FAULT_B; ++channel) {
            descriptor_t *d = &active_bench->descriptors[channel];
            if (d->job == job && !d->stopped && job->state != RT_AI_JOB_COMPLETE) {
                d->retained = job->lease;
                job->lease.used = 0;
                return;
            }
        }
    }
    rt_ai_arena_release(rt, &job->lease);
}

int bench_ack(bench_t *b, unsigned channel, uint32_t epoch, uint32_t cookie, uint32_t generation)
{
    descriptor_t *d = &b->descriptors[channel];
    if (!d->done || d->stopped || d->epoch != epoch || d->cookie != cookie || d->generation != generation)
        return RT_AI_ERR_STALE;
    d->stopped = 1;
    if (b->policy == LEASE) rt_ai_arena_release(&b->runtime, &d->retained);
    if (b->policy == DOMAIN || b->policy == PAUSE) {
        for (unsigned i = FAULT_A; i <= FAULT_B; ++i)
            if (b->descriptors[i].job != NULL && !b->descriptors[i].stopped) return RT_AI_OK;
        for (unsigned i = FAULT_A; i <= FAULT_B; ++i)
            rt_ai_arena_release(&b->runtime, &b->descriptors[i].retained);
    }
    return RT_AI_OK;
}

int submit(bench_t *b, work_t *work, unsigned channel, uint32_t dma_us, uint32_t cpu_us,
           uint64_t now, uint64_t deadline, unsigned id, int admission)
{
    rt_ai_aeg_t aeg = {0};
    aeg.header.version = RT_AI_AEG_VERSION;
    aeg.header.arena_size = FRAME;
    aeg.header.segment_count = cpu_us != 0 ? 2 : 1;
    aeg.deployable = 1;
    aeg.legacy = !admission;
    aeg.segments = aeg.storage;
    aeg.storage[0] = (rt_ai_aeg_segment_t){1, channel, 0, 0, 0, FRAME};
    aeg.storage[1] = (rt_ai_aeg_segment_t){2, CPU, 0, 1, 0, FRAME};
    aeg.wcet_us[0] = dma_us;
    aeg.wcet_us[1] = cpu_us;
    aeg.relative_deadline_us = (uint32_t)(deadline - now);
    aeg.input_bytes = aeg.output_bytes = 1;
    if (rt_ai_session_create(&b->runtime, &aeg, &work->session) != RT_AI_OK) return RT_AI_ERR_INVALID;
    if (admission) {
        char binding = 0;
        rt_ai_invocation_t invoke = {.input = &binding, .input_size = 1, .output = &binding, .output_size = 1};
        rt_ai_submit_policy_t policy = {.now_us = now, .deadline_us = deadline, .run_id = id};
        rt_ai_admission_result_t result;
        return rt_ai_submit_async_v2(&work->session, &invoke, &policy, &result, &work->job);
    }
    int status = rt_ai_submit_async(&work->session, now, deadline, &work->job);
    if (status == RT_AI_OK) work->job.job_id = id;
    return status;
}

int noop_submit(void *user, const rt_ai_aeg_segment_t *seg, uint32_t epoch, uint32_t cookie)
{ (void)user; (void)seg; (void)epoch; (void)cookie; return RT_AI_OK; }
int noop_cancel(void *user, uint32_t epoch, uint32_t cookie)
{ (void)user; (void)epoch; (void)cookie; return RT_AI_OK; }
int noop_reset(void *user, uint32_t epoch)
{ (void)user; (void)epoch; return RT_AI_OK; }

uint32_t fingerprint(const uint8_t *buf, size_t bytes)
{
    uint32_t hash = UINT32_C(2166136261);
    for (size_t i = 0; i < bytes; ++i) hash = (hash ^ buf[i]) * UINT32_C(16777619);
    return hash;
}
