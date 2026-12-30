#include "zed.h"

uint32_t zed_crc(uint32_t n) {
    return n * 37u + 7u;
}
