#define _GNU_SOURCE
#include <assert.h>
#include <inttypes.h>
#include <pthread.h>
#include <sched.h>
#include <stdio.h>
#include <time.h>
#include "bench.h"

enum { LOOPS = 2500, MAX_THREADS = 8 };
static _Alignas(64) unsigned char arena[8 * FRAME];
static bench_t shared;
static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_barrier_t begin;
static _Thread_local uint64_t wait_ns, held_ns;
static int cpus[MAX_THREADS];
static unsigned available_cpus;

typedef struct { uint64_t elapsed, wait, held; int status; } sample_t;
static sample_t measurements[MAX_THREADS][LOOPS];

static uint64_t clock_ns(void)
{
    struct timespec ts;
    assert(!clock_gettime(CLOCK_MONOTONIC_RAW, &ts));
    return (uint64_t)ts.tv_sec * 1000000000ULL + ts.tv_nsec;
}

unsigned long rt_ai_port_lock(void)
{
    uint64_t before = clock_ns();
    assert(!pthread_mutex_lock(&lock));
    uint64_t acquired = clock_ns();
    wait_ns += acquired - before;
    return acquired;
}

void rt_ai_port_unlock(unsigned long acquired)
{
    held_ns += clock_ns() - acquired;
    assert(!pthread_mutex_unlock(&lock));
}

static void *worker(void *argument)
{
    unsigned id = *(unsigned *)argument;
    cpu_set_t affinity;
    CPU_ZERO(&affinity);
    CPU_SET(cpus[id % available_cpus], &affinity);
    assert(!pthread_setaffinity_np(pthread_self(), sizeof affinity, &affinity));
    int result = pthread_barrier_wait(&begin);
    assert(result == 0 || result == PTHREAD_BARRIER_SERIAL_THREAD);
    for (unsigned i = 0; i < LOOPS; ++i) {
        work_t job;
        wait_ns = held_ns = 0;
        uint64_t start = clock_ns();
        int status = submit(&shared, &job, HEALTHY_DMA, 5, 20, 1, 10000, id + 1, 1);
        measurements[id][i] = (sample_t){clock_ns() - start, wait_ns, held_ns, status};
        if (status == RT_AI_OK) {
            assert(rt_ai_cancel(&job.job) == RT_AI_OK);
        } else {
            assert(status == RT_AI_BUSY || status == RT_AI_ERR_RESOURCE);
        }
    }
    return NULL;
}

static void scaling(void)
{
    puts("sim_jobs,replicate,elapsed_ns");
    for (unsigned n = 0; n <= 7; ++n) {
        rt_ai_schedule_snapshot_t snapshot = {.now_us = 1, .job_count = n};
        rt_ai_aeg_t graph = {0};
        graph.header.segment_count = 2;
        graph.segments = graph.storage;
        graph.storage[0].resource = HEALTHY_DMA;
        graph.storage[1].resource = CPU;
        graph.storage[1].dependency_mask = 1;
        graph.wcet_us[0] = 5;
        graph.wcet_us[1] = 20;
        for (unsigned i = 0; i < n; ++i) {
            snapshot.jobs[i] = (rt_ai_sim_job_t){.release_us = 1, .deadline_us = 200 + i, .segment_count = 2};
            snapshot.jobs[i].segments[0] = (rt_ai_sim_segment_t){.resource = HEALTHY_DMA, .cost_us = 5};
            snapshot.jobs[i].segments[1] = (rt_ai_sim_segment_t){.resource = CPU, .dependency_mask = 1, .cost_us = 20};
        }
        for (unsigned i = 0; i < LOOPS; ++i) {
            uint64_t finish, before = clock_ns();
            int status = rt_ai_sim_edf(&graph, &snapshot, 1000, &finish);
            uint64_t elapsed = clock_ns() - before;
            assert(status == RT_AI_OK && finish <= 1000);
            if (i >= 500) {
                printf("%u,%u,%" PRIu64 "\n", n, i - 500, elapsed);
            }
        }
    }
}

int main(int argc, char **argv)
{
    (void)argv;
    if (argc == 2) {
        scaling();
        return 0;
    }
    cpu_set_t affinity;
    assert(!sched_getaffinity(0, sizeof affinity, &affinity));
    available_cpus = 0;
    for (int i = 0; i < CPU_SETSIZE && available_cpus < MAX_THREADS; ++i) {
        if (CPU_ISSET(i, &affinity)) {
            cpus[available_cpus++] = i;
        }
    }
    assert(available_cpus >= 1);
    if (available_cpus < MAX_THREADS) {
        fprintf(stderr, "Note: %u CPUs available; wrapping thread affinities across available CPUs.\n",
                available_cpus);
    }
    puts("threads,thread,replicate,submission_ns,mutex_wait_ns,mutex_held_ns,status");
    for (unsigned n = 1; n <= MAX_THREADS; n *= 2) {
        bench_init(&shared, LEASE, arena, sizeof arena);
        for (unsigned r = 0; r < RT_AI_MAX_RESOURCES; ++r) {
            rt_ai_provider_t provider = {
                .resource = r, .submit = noop_submit, .cancel = noop_cancel, .reset = noop_reset
            };
            assert(rt_ai_provider_register(&shared.runtime, &provider) == RT_AI_OK);
        }
        pthread_t threads[MAX_THREADS];
        unsigned ids[MAX_THREADS];
        assert(!pthread_barrier_init(&begin, NULL, n));
        for (unsigned t = 0; t < n; ++t) {
            ids[t] = t;
            assert(!pthread_create(&threads[t], NULL, worker, &ids[t]));
        }
        for (unsigned t = 0; t < n; ++t) {
            assert(!pthread_join(threads[t], NULL));
        }
        pthread_barrier_destroy(&begin);
        for (unsigned t = 0; t < n; ++t) {
            for (unsigned i = 500; i < LOOPS; ++i) {
                sample_t x = measurements[t][i];
                printf("%u,%u,%u,%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",%d\n",
                       n, t, i - 500, x.elapsed, x.wait, x.held, x.status);
            }
        }
    }
    return 0;
}
