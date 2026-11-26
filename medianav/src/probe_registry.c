#include "probe_registry.h"

#define MAX_DEPTH 32
#define NAME_CHARS 256
#define DATA_BYTES 4096
#define HEX_SHOWN 512

static WCHAR path[1024];
static WCHAR value_name[NAME_CHARS];
static DWORD data_words[DATA_BYTES / 4];

static void quoted(Out *out, LPCWSTR text, unsigned count)
{
    out_text(out, "\"");
    for (unsigned i = 0; i < count && text[i]; i++) {
        if (text[i] == L'\\' || text[i] == L'"')
            out_text(out, "\\");
        out_wide(out, &text[i], 1);
    }
    out_text(out, "\"");
}

static void value(Out *out, LPCWSTR name, DWORD type, const BYTE *data, DWORD size)
{
    if (name[0])
        quoted(out, name, NAME_CHARS);
    else
        out_text(out, "@");
    out_text(out, "=");
    const WCHAR *text = (const WCHAR *)data;
    unsigned chars = size / 2;
    if ((type == REG_SZ || type == REG_EXPAND_SZ) && size % 2 == 0) {
        out_text(out, type == REG_SZ ? "sz:" : "expand_sz:");
        quoted(out, text, chars);
    } else if (type == REG_MULTI_SZ && size % 2 == 0) {
        out_text(out, "multi_sz:");
        unsigned i = 0;
        BOOL first = TRUE;
        while (i < chars && text[i]) {
            unsigned n = 0;
            while (i + n < chars && text[i + n])
                n++;
            if (!first)
                out_text(out, ",");
            quoted(out, &text[i], n);
            first = FALSE;
            i += n + 1;
        }
    } else if (type == REG_DWORD && size == 4) {
        out_text(out, "dword:");
        out_hex(out, *(const DWORD *)data, 8);
    } else {
        out_text(out, "hex(");
        out_uint(out, type);
        out_text(out, "):");
        for (DWORD i = 0; i < size && i < HEX_SHOWN; i++) {
            if (i)
                out_text(out, ",");
            out_hex(out, data[i], 2);
        }
        if (size > HEX_SHOWN) {
            out_text(out, ",... ; ");
            out_uint(out, size);
            out_text(out, " bytes");
        }
    }
    out_text(out, "\r\n");
}

static void error(Out *out, RegistryStats *stats, const char *what, DWORD index, LONG code)
{
    stats->errors++;
    out_text(out, "; ");
    out_text(out, what);
    out_text(out, " ");
    out_uint(out, index);
    out_text(out, ": error ");
    out_uint(out, (DWORD)code);
    out_text(out, "\r\n");
}

static void dump_key(Out *out, HKEY key, unsigned length, unsigned depth, RegistryStats *stats)
{
    stats->keys++;
    out_text(out, "\r\n[");
    out_wide(out, path, length);
    out_text(out, "]\r\n");
    for (DWORD index = 0;; index++) {
        DWORD name_chars = NAME_CHARS;
        DWORD type = 0;
        DWORD size = DATA_BYTES;
        LONG status = RegEnumValueW(key, index, value_name, &name_chars, NULL, &type, (BYTE *)data_words, &size);
        if (status == ERROR_NO_MORE_ITEMS)
            break;
        if (status != ERROR_SUCCESS) {
            error(out, stats, "value", index, status);
            if (status == ERROR_MORE_DATA)
                continue;
            break;
        }
        stats->values++;
        value_name[name_chars < NAME_CHARS ? name_chars : NAME_CHARS - 1] = 0;
        value(out, value_name, type, (const BYTE *)data_words, size);
    }
    if (depth >= MAX_DEPTH) {
        out_text(out, "; depth limit, subkeys not listed\r\n");
        return;
    }
    for (DWORD index = 0;; index++) {
        WCHAR name[NAME_CHARS];
        DWORD name_chars = NAME_CHARS;
        LONG status = RegEnumKeyExW(key, index, name, &name_chars, NULL, NULL, NULL, NULL);
        if (status == ERROR_NO_MORE_ITEMS)
            break;
        if (status != ERROR_SUCCESS) {
            error(out, stats, "subkey", index, status);
            if (status == ERROR_MORE_DATA)
                continue;
            break;
        }
        name[name_chars < NAME_CHARS ? name_chars : NAME_CHARS - 1] = 0;
        unsigned child = length;
        if (child < sizeof path / sizeof path[0] - 1)
            path[child++] = L'\\';
        for (unsigned i = 0; name[i] && child < sizeof path / sizeof path[0] - 1; i++)
            path[child++] = name[i];
        HKEY sub;
        status = RegOpenKeyExW(key, name, 0, REG_ACCESS, &sub);
        if (status != ERROR_SUCCESS) {
            out_text(out, "\r\n[");
            out_wide(out, path, child);
            out_text(out, "]\r\n");
            error(out, stats, "open", index, status);
            continue;
        }
        dump_key(out, sub, child, depth + 1, stats);
        RegCloseKey(sub);
    }
}

static void dump_root(Out *out, HKEY root, const WCHAR *name, RegistryStats *stats)
{
    unsigned length = 0;
    while (name[length]) {
        path[length] = name[length];
        length++;
    }
    dump_key(out, root, length, 0, stats);
}

void registry_dump(Out *out, RegistryStats *stats)
{
    stats->keys = stats->values = stats->errors = 0;
    out_text(out, "; dCipher probe: live registry, read only\r\n");
    dump_root(out, HKEY_LOCAL_MACHINE, L"HKEY_LOCAL_MACHINE", stats);
    dump_root(out, HKEY_CURRENT_USER, L"HKEY_CURRENT_USER", stats);
}
