#include <assert.h>
#include <inttypes.h>
#include <stdio.h>
#include "bench.h"

static _Alignas(64) unsigned char arena[4 * FRAME];
static bench_t b;
int main(void) {
    puts("counter,initial,after,status");
    uint32_t starts[]={UINT32_MAX-1,UINT32_MAX,0};
    for(unsigned i=0;i<3;i++) {
        bench_init(&b,LEASE,arena,sizeof arena);
        b.runtime.lease_generation=starts[i];
        rt_ai_arena_lease_t lease={0};
        int status=rt_ai_arena_lease(&b.runtime,FRAME,&lease);
        printf("lease_generation,%" PRIu32 ",%" PRIu32 ",%d\n",starts[i],b.runtime.lease_generation,status);
        assert(status==RT_AI_OK);
        assert(b.runtime.lease_generation==(uint32_t)(starts[i]+1U));
    }
    for(unsigned i=0;i<3;i++) {
        bench_init(&b,LEASE,arena,sizeof arena);
        rt_ai_provider_t provider={.resource=FAULT_A,.submit=noop_submit,.cancel=noop_cancel,.reset=noop_reset};
        assert(rt_ai_provider_register(&b.runtime,&provider)==RT_AI_OK);
        b.runtime.epoch[FAULT_A]=starts[i];
        int status=rt_ai_reset_device(&b.runtime,FAULT_A);
        printf("epoch,%" PRIu32 ",%" PRIu32 ",%d\n",starts[i],b.runtime.epoch[FAULT_A],status);
        assert(status==RT_AI_OK);
        assert(b.runtime.epoch[FAULT_A]==(uint32_t)(starts[i]+1U));
    }
}
