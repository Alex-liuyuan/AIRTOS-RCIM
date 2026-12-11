#include <stdint.h>
#include "string.h"

void *memcpy(void *dest, const void *src, size_t count)
{
    unsigned char *d = dest;
    const unsigned char *s = src;
    if ((((uintptr_t)d | (uintptr_t)s) & 7) == 0) {
        typedef uint64_t alias64 __attribute__((may_alias));
        while (count >= 8) {
            *(alias64 *)d = *(const alias64 *)s;
            d += 8; s += 8; count -= 8;
        }
    }
    while (count--) *d++ = *s++;
    return dest;
}

void *memset(void *dest, int value, size_t count)
{
    unsigned char *d = dest;
    if (value == 0 && ((uintptr_t)d & 7) == 0) {
        typedef uint64_t alias64 __attribute__((may_alias));
        while (count >= 8) {
            *(alias64 *)d = 0;
            d += 8; count -= 8;
        }
    }
    while (count--) *d++ = (unsigned char)value;
    return dest;
}

int memcmp(const void *left, const void *right, size_t count)
{
    const unsigned char *a = left, *b = right;
    if ((((uintptr_t)a | (uintptr_t)b) & 7) == 0) {
        typedef uint64_t alias64 __attribute__((may_alias));
        while (count >= 8 && *(const alias64 *)a == *(const alias64 *)b) {
            a += 8; b += 8; count -= 8;
        }
    }
    while (count--) {
        if (*a != *b) return *a - *b;
        ++a; ++b;
    }
    return 0;
}
