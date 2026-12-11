#ifndef RV_STDIO_H
#define RV_STDIO_H
#include <stdarg.h>
#include <stddef.h>
static inline int vsnprintf(char *buf, size_t cap, const char *fmt, va_list args)
{ (void)buf; (void)cap; (void)fmt; (void)args; return -1; }
#endif
