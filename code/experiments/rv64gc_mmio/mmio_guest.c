typedef unsigned int u32;
#define WORD(address) (*(volatile u32 *)(unsigned long)(address))
#define DMA(channel, index) WORD(0x70000000UL + 64 * (channel) + 4 * (index))
#define CLOCK WORD(0x700000e0UL)
#define MODE WORD(0x700000e4UL)
#define STATUS WORD(0x80400004UL)

static void start(unsigned channel, u32 src, u32 dst, u32 generation)
{
    DMA(channel, 0) = src;
    DMA(channel, 1) = dst;
    DMA(channel, 2) = generation;
    DMA(channel, 3) = 1;
}

void run(void)
{
    const unsigned old_source = 0x80200000, new_source = 0x80210000;
    const unsigned lease_a = 0x80310000, lease_b = 0x80320000;
    unsigned held = 3, released = 0;
    for (unsigned offset = 0; offset < 2048; offset += 4) {
        WORD(old_source + offset) = 0xaabbccdd;
        WORD(new_source + offset) = 0x99887766;
    }
    start(0, old_source, lease_a, 7);
    start(1, old_source, lease_b, 13);
    while (CLOCK == 0) {}
    unsigned retired_at = CLOCK;
    unsigned before = DMA(0, 7);
    DMA(0, 4) = 1;
    while (CLOCK < retired_at + 2 && DMA(0, 6) == 0) {}
    if (DMA(0, 7) <= before || WORD(lease_a + 64 * before) != 0xaabbccdd) {
        STATUS = 11;
        return;
    }
    if (DMA(0, 6) == 0) {
        DMA(0, 5) = 1;
        while (CLOCK < retired_at + 4 && DMA(0, 6) == 0) {}
    }
    if (DMA(0, 6) == 7 && (held & 1U)) {
        held &= ~1U;
        ++released;
    }
    if (MODE == 2) {
        STATUS = held == 3 && released == 0 && DMA(2, 3) == 0 ? 3 : 12;
        return;
    }
    if (held != 2 || released != 1 || DMA(1, 6) || DMA(1, 8)) {
        STATUS = 13;
        return;
    }
    start(2, new_source, lease_a, 8);
    while (DMA(2, 8) == 0) {}
    if (DMA(0, 6) == 7 && (held & 1U)) ++released;
    for (unsigned offset = 0; offset < 256; offset += 4) {
        if (WORD(lease_a + offset) != 0x99887766 || WORD(lease_b + offset) != 0xaabbccdd) {
            STATUS = 14;
            return;
        }
    }
    STATUS = released == 1 && held == 2 ? MODE + 1 : 15;
}
