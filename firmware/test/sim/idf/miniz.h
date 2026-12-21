#pragma once
/* The ROM's miniz compressor (esp_rom/include/miniz.h): the part the board uses, run by the host's zlib (sim_net.c). */
#include <stdbool.h>
#include <stddef.h>
#include <zlib.h>

enum {
    TDEFL_WRITE_ZLIB_HEADER = 0x01000,
    TDEFL_GREEDY_PARSING_FLAG = 0x04000,
    TDEFL_MAX_PROBES_MASK = 0xFFF,
};
typedef enum {
    TDEFL_STATUS_BAD_PARAM = -2,
    TDEFL_STATUS_PUT_BUF_FAILED = -1,
    TDEFL_STATUS_OKAY = 0,
    TDEFL_STATUS_DONE = 1,
} tdefl_status;
typedef enum { TDEFL_NO_FLUSH = 0, TDEFL_SYNC_FLUSH = 2, TDEFL_FULL_FLUSH = 3, TDEFL_FINISH = 4 } tdefl_flush;
typedef int (*tdefl_put_buf_func_ptr)(const void *pBuf, int len, void *pUser);
typedef struct {
    int flags;
    bool open; /* `zs` initialised */
    z_stream zs;
    unsigned char rom_size[160 * 1024]; /* the ROM's compressor is this large with TDEFL_LESS_MEMORY */
} tdefl_compressor;

tdefl_status tdefl_init(tdefl_compressor *d, tdefl_put_buf_func_ptr pPut_buf_func, void *pPut_buf_user, int flags);
tdefl_status tdefl_compress(tdefl_compressor *d, const void *pIn_buf, size_t *pIn_buf_size, void *pOut_buf,
                            size_t *pOut_buf_size, tdefl_flush flush);
