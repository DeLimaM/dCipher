#include "out.h"
#include "log.h"

static void drain(Out *out)
{
    if (!out->used || out->failed)
        return;
    DWORD done = 0;
    if (!WriteFile(out->file, out->buffer, out->used, &done, NULL) || done != out->used)
        out->failed = TRUE;
    else
        out->written += out->used;
    out->used = 0;
}

BOOL out_open(Out *out, LPCWSTR name, DWORD limit)
{
    WCHAR path[260];
    log_beside(name, path, 260);
    out->file = CreateFileW(path, GENERIC_WRITE, FILE_SHARE_READ, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    out->written = 0;
    out->limit = limit;
    out->truncated = FALSE;
    out->failed = FALSE;
    out->used = 0;
    return out->file != INVALID_HANDLE_VALUE;
}

void out_bytes(Out *out, const char *data, unsigned count)
{
    if (out->failed)
        return;
    for (unsigned i = 0; i < count; i++) {
        if (out->written + out->used >= out->limit) {
            out->truncated = TRUE;
            return;
        }
        if (out->used == sizeof out->buffer)
            drain(out);
        out->buffer[out->used++] = data[i];
    }
}

void out_text(Out *out, const char *text)
{
    unsigned n = 0;
    while (text[n])
        n++;
    out_bytes(out, text, n);
}

void out_wide(Out *out, LPCWSTR text, unsigned count)
{
    /* Each UTF-16 unit is encoded on its own: a surrogate pair becomes two 3-byte sequences (CESU-8). */
    for (unsigned i = 0; i < count && text[i]; i++) {
        unsigned c = text[i] & 0xFFFF;
        char bytes[3];
        unsigned n;
        if (c < 0x80) {
            bytes[0] = (char)c;
            n = 1;
        } else if (c < 0x800) {
            bytes[0] = (char)(0xC0 | (c >> 6));
            bytes[1] = (char)(0x80 | (c & 0x3F));
            n = 2;
        } else {
            bytes[0] = (char)(0xE0 | (c >> 12));
            bytes[1] = (char)(0x80 | ((c >> 6) & 0x3F));
            bytes[2] = (char)(0x80 | (c & 0x3F));
            n = 3;
        }
        out_bytes(out, bytes, n);
    }
}

void out_close(Out *out)
{
    drain(out);
    FlushFileBuffers(out->file);
    CloseHandle(out->file);
}

void out_uint(Out *out, DWORD value)
{
    char digits[10];
    unsigned n = 0;
    do {
        digits[n++] = (char)('0' + value % 10);
        value /= 10;
    } while (value);
    while (n)
        out_bytes(out, &digits[--n], 1);
}

void out_hex(Out *out, DWORD value, unsigned digits)
{
    while (digits--) {
        char c = "0123456789abcdef"[(value >> (4 * digits)) & 0xF];
        out_bytes(out, &c, 1);
    }
}
