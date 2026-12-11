.section .text.start
.global _start
_start:
    li sp, 0x80500000
    call run
1:  j 1b
