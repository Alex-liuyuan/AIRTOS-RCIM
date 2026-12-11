.section .text.start
.globl _start
_start:
    csrr a0, mhartid
    li t0, 1
    bne a0,t0,1f
    la sp, _stack
    call guest_main
1:  wfi
    j 1b
