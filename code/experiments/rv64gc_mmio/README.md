# Optional Bare-Metal RV64GC and Renode Virtual-DMA MMIO Harness

This directory preserves the optional freestanding RV64GC guest firmware and Renode virtual-DMA peripheral models used for virtual-DMA cross-validation (main-text Figure 5c and Table 3).

It is not executed by default inside `code/run` so that the standard offline benchmark runs cleanly on any Linux host with only `gcc` and `python3`.

## Requirements (Optional)
- `riscv64-unknown-elf-gcc` (RV64GC / `lp64d` bare-metal cross-compiler)
- Renode (`>= 1.15`)

## Files
- `guest.c`, `memory.c`, `start.S`, `guest.ld`, `stdio.h`, `string.h`: freestanding RV64GC E1 guest.
- `mmio_guest.c`, `mmio_start.S`: MMIO-driven virtual-DMA register guest.
- `device.py`, `dma_mmio.py`, `platform.repl`: Renode peripheral and platform definitions.
