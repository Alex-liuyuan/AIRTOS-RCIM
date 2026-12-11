#define _GNU_SOURCE
#include <assert.h>
#include <pthread.h>
#include <sched.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

enum { DEFAULT_REPEATS = 200000 };

static _Alignas(64) _Atomic int x;
static _Alignas(64) _Atomic int y;
static _Alignas(64) int result[2];
static pthread_barrier_t begin_bar, finish_bar;
static int mode;
static int repeats = DEFAULT_REPEATS;
static int pinned_cpus[3];
static unsigned available_cpus;

static void pin_to_cpu(int cpu_id)
{
    cpu_set_t set;
    CPU_ZERO(&set);
    CPU_SET(cpu_id, &set);
    (void)pthread_setaffinity_np(pthread_self(), sizeof set, &set);
}

static void *worker(void *arg)
{
    unsigned id = (unsigned)(uintptr_t)arg;
    pin_to_cpu(pinned_cpus[id % available_cpus]);
    for (int m = 0; m < 3; ++m) {
        for (int i = 0; i < repeats; ++i) {
            int rc = pthread_barrier_wait(&begin_bar);
            assert(rc == 0 || rc == PTHREAD_BARRIER_SERIAL_THREAD);
            _Atomic int *own = id ? &y : &x;
            _Atomic int *other = id ? &x : &y;
            if (mode == 1) {
                atomic_store_explicit(own, 1, memory_order_release);
                result[id] = atomic_load_explicit(other, memory_order_acquire);
            } else {
                atomic_store_explicit(own, 1, memory_order_relaxed);
                if (mode == 2) {
                    atomic_thread_fence(memory_order_seq_cst);
                }
                result[id] = atomic_load_explicit(other, memory_order_relaxed);
            }
            rc = pthread_barrier_wait(&finish_bar);
            assert(rc == 0 || rc == PTHREAD_BARRIER_SERIAL_THREAD);
        }
    }
    return NULL;
}

int main(int argc, char **argv)
{
    FILE *raw = NULL;
    if (argc >= 2 && argv[1][0] != '\0') {
        raw = fopen(argv[1], "w");
        assert(raw != NULL);
        fputs("mode,iteration,r0,r1\n", raw);
    }
    if (argc >= 3) {
        int parsed = atoi(argv[2]);
        if (parsed > 0) {
            repeats = parsed;
        }
    }

    cpu_set_t affinity;
    assert(!sched_getaffinity(0, sizeof affinity, &affinity));
    available_cpus = 0;
    for (int i = 0; i < CPU_SETSIZE && available_cpus < 3; ++i) {
        if (CPU_ISSET(i, &affinity)) {
            pinned_cpus[available_cpus++] = i;
        }
    }
    assert(available_cpus >= 1);
    pin_to_cpu(pinned_cpus[2 % available_cpus]);

    assert(!pthread_barrier_init(&begin_bar, NULL, 3));
    assert(!pthread_barrier_init(&finish_bar, NULL, 3));

    pthread_t threads[2];
    for (unsigned i = 0; i < 2; ++i) {
        assert(!pthread_create(&threads[i], NULL, worker, (void *)(uintptr_t)i));
    }

    const char *names[] = {"relaxed", "release_acquire", "seq_cst_fence"};
    puts("{\"scope\":\"Linux POSIX pthread store-buffering microbenchmark (host CPU, not DMA hardware)\",\"conditions\":[");
    for (mode = 0; mode < 3; ++mode) {
        unsigned zero_zero = 0, other = 0;
        for (int i = 0; i < repeats; ++i) {
            atomic_store_explicit(&x, 0, memory_order_relaxed);
            atomic_store_explicit(&y, 0, memory_order_relaxed);
            int rc = pthread_barrier_wait(&begin_bar);
            assert(rc == 0 || rc == PTHREAD_BARRIER_SERIAL_THREAD);
            rc = pthread_barrier_wait(&finish_bar);
            assert(rc == 0 || rc == PTHREAD_BARRIER_SERIAL_THREAD);
            assert(result[0] >= 0 && result[0] <= 1 && result[1] >= 0 && result[1] <= 1);
            if (result[0] == 0 && result[1] == 0) {
                zero_zero++;
            } else {
                other++;
            }
            if (raw != NULL) {
                fprintf(raw, "%s,%d,%d,%d\n", names[mode], i, result[0], result[1]);
            }
        }
        if (mode == 2) {
            assert(zero_zero == 0);
        }
        printf("%s{\"mode\":\"%s\",\"iterations\":%d,\"zero_zero\":%u,\"other\":%u}",
               mode ? "," : "", names[mode], repeats, zero_zero, other);
    }
    puts("]}");

    for (unsigned i = 0; i < 2; ++i) {
        assert(!pthread_join(threads[i], NULL));
    }
    pthread_barrier_destroy(&begin_bar);
    pthread_barrier_destroy(&finish_bar);
    if (raw != NULL) {
        fclose(raw);
    }
    return 0;
}
