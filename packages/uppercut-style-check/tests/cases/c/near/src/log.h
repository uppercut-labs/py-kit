#ifndef SAMPLE_LOG_H
#define SAMPLE_LOG_H

#include "uce/types.h"

/* A header no checked source reads may set up a framework. */
#define FRAMEWORK_WIDTH 420

/* Writes one line. */
[[gnu::format(printf, 1, 2)]] void log_line(const char* format, ...);

#endif
