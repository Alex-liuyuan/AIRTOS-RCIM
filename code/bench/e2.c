#include <string.h>
#include "bench.h"

enum { REQUESTS = 120, QUEUE_LIMIT = 8 };
enum { WAITING, ACTIVE, COMPLETE, EXPIRED, QUEUE_FULL, DENIED };
typedef struct {
    uint64_t arrival, deadline;
    uint32_t image, service, label, prediction, expected_hash;
} request_t;
typedef struct {
    uint64_t admit, dma_start, read, finish, terminal;
    uint32_t state, actual_hash, payload_ok, retries, lease_offset, lease_generation;
} response_t;
typedef struct {
    uint64_t admit_gate_at, fault_at, ack_a, ack_b, end, byte_us, blocked_before_fault;
    uint32_t peak_bytes, stale_events_rejected, isolation_collisions, invalid_ack_rejected, residue, fixed_reserved,
        offset_a, offset_b, epoch_a, epoch_b, cookie_a, cookie_b, generation_a, generation_b;
} track_t;
typedef struct {
    uint64_t at;
    uint32_t epoch, cookie;
} interrupt_t;

static _Alignas(64) uint8_t arena[8 * FRAME];
typedef struct {
    bench_t bench;
    work_t jobs[RT_AI_MAX_JOBS], faults[2];
    rt_ai_arena_lease_t partitions[2];
    interrupt_t irq[2];
    const uint8_t *frames;
    const request_t *requests;
    response_t *responses;
    unsigned pool, cpu_budget, dma_cost;
} line_t;

static unsigned request_index(rt_ai_job_t *job) { return (unsigned)(job->run_id - 1); }

static int healthy_dma(void *user, const rt_ai_aeg_segment_t *seg, uint32_t epoch, uint32_t cookie)
{
    line_t *line = user;
    unsigned i = request_index(line->bench.runtime.active_job[HEALTHY_DMA]);
    (void)seg;
    if (i >= REQUESTS) return RT_AI_ERR_INVALID;
    uint64_t now = rt_ai_port_now_us();
    line->responses[i].dma_start = now;
    line->irq[HEALTHY_DMA] = (interrupt_t){now + line->dma_cost, epoch, cookie};
    return RT_AI_OK;
}

static int healthy_cpu(void *user, const rt_ai_aeg_segment_t *seg, uint32_t epoch, uint32_t cookie)
{
    line_t *line = user;
    rt_ai_job_t *job = line->bench.runtime.active_job[CPU];
    unsigned i = request_index(job);
    (void)seg;
    if (i >= REQUESTS) return RT_AI_ERR_INVALID;
    const request_t *r = &line->requests[i];
    response_t *o = &line->responses[i];
    uint64_t now = rt_ai_port_now_us();
    o->read = now;
    const uint8_t *bytes = arena + job->lease.offset;
    o->payload_ok = memcmp(bytes, line->frames + r->image * FRAME, FRAME) == 0;
    o->actual_hash = o->payload_ok ? r->expected_hash : fingerprint(bytes, FRAME);
    unsigned cost = r->service > line->cpu_budget ? r->service : line->cpu_budget;
    line->irq[CPU] = (interrupt_t){now + cost, epoch, cookie};
    return RT_AI_OK;
}

static void finish_interrupt(line_t *line, unsigned device, uint64_t now)
{
    interrupt_t *irq = &line->irq[device];
    if (!irq->at || irq->at != now) return;
    rt_ai_runtime_t *rt = &line->bench.runtime;
    rt_ai_job_t *job = rt->active_job[device];
    irq->at = 0;
    if (job == NULL || irq->epoch != rt->epoch[device] || irq->cookie != rt->active_cookie[device]) return;
    unsigned i = request_index(job);
    if (device == HEALTHY_DMA)
        memcpy(arena + job->lease.offset, line->frames + line->requests[i].image * FRAME, FRAME);
    if (rt_ai_complete_isr(rt, device, irq->epoch, irq->cookie, RT_AI_OK) == RT_AI_OK &&
        job->state == RT_AI_JOB_COMPLETE) {
        line->responses[i].finish = now;
        line->responses[i].terminal = now;
        line->responses[i].state = COMPLETE;
    }
}

static unsigned occupied(const line_t *line)
{
    unsigned count = 0;
    for (unsigned i = 0; i < RT_AI_MAX_LEASES; ++i) count += line->bench.runtime.leases[i].used != 0;
    return count;
}

static int start_fault(line_t *line, uint64_t now, track_t *t)
{
    bench_t *b = &line->bench;
    for (unsigned i = 0; i < 2; ++i) {
        rt_ai_arena_release(&b->runtime, &line->partitions[i]);
        if (submit(b, &line->faults[i], FAULT_A + i, 1, 0, now, now + 1000000, 1001 + i, 0) != RT_AI_OK)
            return -1;
    }
    bench_poll(b, now);
    for (unsigned i = 0; i < 2; ++i) {
        rt_ai_job_t *job = &line->faults[i].job;
        if (bench_bind(b, FAULT_A + i, job)) return -2;
        descriptor_t *d = &b->descriptors[FAULT_A + i];
        if (i == 0) {
            t->offset_a = (uint32_t)job->lease.offset;
            t->epoch_a = d->epoch;
            t->cookie_a = d->cookie;
            t->generation_a = d->generation;
        } else {
            t->offset_b = (uint32_t)job->lease.offset;
            t->epoch_b = d->epoch;
            t->cookie_b = d->cookie;
            t->generation_b = d->generation;
        }
        if (rt_ai_cancel(job) != RT_AI_OK || d->retained.used == 0) return -3;
    }
    return 0;
}

static int old_write(line_t *line, unsigned index, track_t *t)
{
    bench_t *b = &line->bench;
    unsigned resource = FAULT_A + index;
    descriptor_t *d = &b->descriptors[resource];
    if (!d->retained.used || d->stopped) return -1;
    for (unsigned j = 0; j < RT_AI_MAX_JOBS; ++j) {
        rt_ai_job_t *job = b->runtime.jobs[j];
        if (job != NULL && job->lease.offset == d->retained.offset) ++t->isolation_collisions;
    }
    memcpy(arena + d->retained.offset, line->frames, 64);
    if (rt_ai_complete_isr(&b->runtime, resource, d->epoch, d->cookie, RT_AI_OK) == RT_AI_ERR_STALE)
        ++t->stale_events_rejected;
    return 0;
}

static int confirm_stop(line_t *line, unsigned index, track_t *t)
{
    unsigned resource = FAULT_A + index;
    descriptor_t *d = &line->bench.descriptors[resource];
    d->done = 1;
    if (bench_ack(&line->bench, resource, d->epoch, d->cookie, d->generation + 1) == RT_AI_ERR_STALE)
        ++t->invalid_ack_rejected;
    int status = bench_ack(&line->bench, resource, d->epoch, d->cookie, d->generation);
    if (status == RT_AI_OK && line->bench.policy == PARTITION) {
        line->partitions[index] = d->retained;
        d->retained.used = 0;
    }
    return status;
}

static unsigned pending_requests(const line_t *line, unsigned seen)
{
    unsigned n = 0;
    for (unsigned i = 0; i < seen; ++i) n += line->responses[i].state == WAITING;
    return n;
}

static void submit_waiting(line_t *line, unsigned seen, uint64_t now, unsigned cap, track_t *t)
{
    for (unsigned scan = 0; scan < seen; ++scan) {
        unsigned next = REQUESTS;
        for (unsigned i = 0; i < seen; ++i) {
            if (line->responses[i].state == WAITING && (next == REQUESTS ||
                line->requests[i].deadline < line->requests[next].deadline)) next = i;
        }
        if (next == REQUESTS) break;
        const request_t *r = &line->requests[next];
        response_t *o = &line->responses[next];
        if (occupied(line) >= cap) {
            if (t->fault_at != 0 && now < t->fault_at && now >= t->admit_gate_at) ++t->blocked_before_fault;
            break;
        }
        unsigned slot = 0;
        while (slot < RT_AI_MAX_JOBS && line->jobs[slot].session.busy) ++slot;
        if (slot == RT_AI_MAX_JOBS) break;
        int status = submit(&line->bench, &line->jobs[slot], HEALTHY_DMA, line->dma_cost,
                           line->cpu_budget, now, r->deadline, next + 1, 1);
        if (status == RT_AI_ERR_RESOURCE || status == RT_AI_BUSY) {
            ++o->retries;
            break;
        }
        if (status != RT_AI_OK) {
            o->state = DENIED;
            o->terminal = now;
            continue;
        }
        o->state = ACTIVE;
        o->admit = now;
        o->lease_offset = (uint32_t)line->jobs[slot].job.lease.offset;
        o->lease_generation = line->bench.runtime.lease_generation;
    }
}

static uint64_t earlier(uint64_t a, uint64_t b) { return b < a ? b : a; }

int run_e2(unsigned policy, unsigned pool, uint32_t cpu_budget, uint32_t dma_cost, uint32_t s,
           unsigned confirm, const uint8_t *frames, const request_t *requests, response_t *responses, track_t *t)
{
    line_t line = {.frames = frames, .requests = requests, .responses = responses,
                   .pool = pool, .cpu_budget = cpu_budget, .dma_cost = dma_cost};
    rt_ai_runtime_t *rt = &line.bench.runtime;
    rt_ai_provider_t providers[] = {
        {.resource = CPU, .submit = healthy_cpu, .user = &line},
        {.resource = HEALTHY_DMA, .submit = healthy_dma, .user = &line},
        {.resource = FAULT_A, .submit = noop_submit, .cancel = noop_cancel},
        {.resource = FAULT_B, .submit = noop_submit, .cancel = noop_cancel},
    };
    memset(responses, 0, REQUESTS * sizeof(*responses));
    memset(t, 0, sizeof(*t));
    bench_init(&line.bench, (int)policy, arena, pool * FRAME);
    for (unsigned i = 0; i < 4; ++i) rt_ai_provider_register(rt, &providers[i]);
    if (policy == PARTITION) {
        for (unsigned k = 0; k < 2; ++k)
            if (rt_ai_arena_lease(rt, FRAME, &line.partitions[k]) != RT_AI_OK) return 1;
        t->fixed_reserved = 2 * FRAME;
    }
    uint64_t inf = UINT64_MAX;
    uint64_t fault = confirm ? requests[30].arrival + 1 : inf;
    uint64_t gate = fault;
    uint64_t first_ack = inf, second_ack = inf;
    if (confirm) {
        /* Stop replenishing the last two slots long enough for committed work
         * to drain. The same setup is used for all shared-pool strategies. */
        uint64_t guard = pool * (uint64_t)s;
        gate = fault > guard ? fault - guard : 0;
        t->admit_gate_at = gate;
        t->fault_at = fault;
        if (confirm != 3) first_ack = fault + 2 * (uint64_t)s;
        if (confirm == 1) second_ack = first_ack;
        else if (confirm == 2) second_ack = fault + 20 * (uint64_t)s;
    }
    uint64_t write_a = confirm ? fault + s : inf;
    uint64_t write_b = confirm ? fault + (confirm == 1 ? 1 : 10) * (uint64_t)s : inf;
    unsigned seen = 0;
    uint64_t end = 0;
    for (unsigned i = 0; i < REQUESTS; ++i)
        if (requests[i].deadline > end) end = requests[i].deadline;
    t->end = end;
    unsigned held = 0;
    uint64_t now = 0, previous = 0;
    for (;;) {
        t->byte_us += (now - previous) * held * FRAME;
        previous = now;
        /* Poll at event boundaries, with device completion applied before
         * deadline expiry. Preserve the runtime's own deadline handling. */
        bench_clock(now);
        finish_interrupt(&line, HEALTHY_DMA, now);
        finish_interrupt(&line, CPU, now);
        bench_poll(&line.bench, now);
        if (now == fault && start_fault(&line, now, t)) return 2;
        if (now == write_a && old_write(&line, 0, t)) return 3;
        if (now == write_b && old_write(&line, 1, t)) return 4;
        if (now == first_ack && confirm_stop(&line, 0, t) != RT_AI_OK) return 5;
        if (now == second_ack && confirm_stop(&line, 1, t) != RT_AI_OK) return 6;
        if (now == first_ack) t->ack_a = now;
        if (now == second_ack) t->ack_b = now;
        held = 0;
        for (unsigned i = FAULT_A; i <= FAULT_B; ++i) held += line.bench.descriptors[i].retained.used != 0;
        if (held * FRAME > t->peak_bytes) t->peak_bytes = held * FRAME;
        for (unsigned i = 0; i < seen; ++i) {
            if (responses[i].state <= ACTIVE && requests[i].deadline <= now) {
                responses[i].state = EXPIRED;
                responses[i].terminal = now;
            }
        }
        unsigned waiting = pending_requests(&line, seen);
        while (seen < REQUESTS && requests[seen].arrival == now) {
            if (waiting == QUEUE_LIMIT) {
                responses[seen].state = QUEUE_FULL;
                responses[seen].terminal = now;
            } else {
                ++waiting;
            }
            ++seen;
        }
        unsigned cap = pool;
        if (policy != PARTITION && confirm && now >= gate && now < fault) cap = pool - 2;
        if (policy == PAUSE && now >= fault && now < second_ack) cap = 0;
        submit_waiting(&line, seen, now, cap, t);
        bench_poll(&line.bench, now);
        if (now == end) break;
        uint64_t next = end;
        if (seen < REQUESTS) next = earlier(next, requests[seen].arrival);
        for (unsigned i = 0; i < seen; ++i)
            if (responses[i].state <= ACTIVE && requests[i].deadline > now)
                next = earlier(next, requests[i].deadline);
        const uint64_t external[] = {gate, fault, write_a, write_b, first_ack, second_ack, line.irq[0].at, line.irq[1].at};
        for (unsigned i = 0; i < sizeof(external) / sizeof(*external); ++i)
            if (external[i] > now) next = earlier(next, external[i]);
        if (next <= now) return 7;
        now = next;
    }
    t->residue = held * FRAME;
    return 0;
}
