/*
 * Mali-200 PP job: see mali_pp.h. Each tile starts from the clear colour of the frame registers, as the PP fills its
 * tile buffer before running a tile's polygon list; the lists are not run, so every tile is written in the clear
 * colour. The conversion to 5-6-5 keeps the top bits of each channel: a choice, no reference from the hardware.
 * Tiles are written whole, as the PP writes them; the driver allocates its targets in whole tiles.
 */
#include "mali_pp.h"

#include <stdio.h>

static uint32_t reg(const uint32_t *regs, uint32_t offset)
{
    return regs[offset / 4];
}

static void say(const MaliPpMemory *mem, const char *line)
{
    if (mem->log) {
        mem->log(mem->opaque, line);
    }
}

uint16_t mali_pp_rgb565(uint32_t clear_color)
{
    uint32_t r = clear_color & 0xff, g = (clear_color >> 8) & 0xff, b = (clear_color >> 16) & 0xff;
    return (uint16_t)((r >> 3) << 11 | (g >> 2) << 5 | (b >> 3));
}

/* Writes tile (x, y) to every write-back unit that mali_pp_run accepted; false if a target line is not mapped. */
static bool write_tile(const uint32_t *regs, const bool *units, unsigned x, unsigned y, const MaliPpMemory *mem)
{
    uint8_t line[MALI_PP_TILE * 2];
    uint16_t pixel = mali_pp_rgb565(reg(regs, MALI_PP_FRAME_CLEAR_COLOR));
    for (unsigned i = 0; i < MALI_PP_TILE; i++) {
        line[2 * i] = pixel & 0xff;
        line[2 * i + 1] = pixel >> 8;
    }
    bool ok = true;
    for (unsigned unit = 0; unit < MALI_PP_WB_UNITS; unit++) {
        if (!units[unit]) {
            continue;
        }
        uint32_t base = MALI_PP_WB_BASE(unit);
        uint32_t pitch = reg(regs, base + MALI_PP_WB_PITCH) * 8;
        uint32_t target = reg(regs, base + MALI_PP_WB_ADDRESS) + x * MALI_PP_TILE * 2;
        for (unsigned row = 0; row < MALI_PP_TILE; row++) {
            uint32_t va = target + (y * MALI_PP_TILE + row) * pitch;
            if (!mem->write(mem->opaque, va, line, sizeof(line))) {
                char text[96];
                snprintf(text, sizeof(text), "write-back %u: target 0x%08x not mapped, tile (%u, %u) left out", unit,
                         va, x, y);
                say(mem, text);
                ok = false;
                break;
            }
        }
    }
    return ok;
}

/* Colour write-back units in B5G6R5, linear: the only ones written; any other enabled unit is logged. */
static void accepted_units(const uint32_t *regs, bool *units, const MaliPpMemory *mem)
{
    for (unsigned unit = 0; unit < MALI_PP_WB_UNITS; unit++) {
        uint32_t base = MALI_PP_WB_BASE(unit);
        uint32_t type = reg(regs, base + MALI_PP_WB_TYPE);
        uint32_t format = reg(regs, base + MALI_PP_WB_PIXEL_FORMAT);
        uint32_t layout = reg(regs, base + MALI_PP_WB_LAYOUT);
        units[unit] = type == MALI_PP_WB_COLOUR && format == MALI_PP_PIXEL_B5G6R5 && layout == MALI_PP_LAYOUT_LINEAR;
        if (!units[unit] && type) {
            char text[96];
            snprintf(text, sizeof(text), "write-back %u: type %u format %u layout %u not written", unit, type, format,
                     layout);
            say(mem, text);
        }
    }
}

MaliPpStats mali_pp_run(const uint32_t *regs, const MaliPpMemory *mem)
{
    MaliPpStats stats = {0};
    bool units[MALI_PP_WB_UNITS];
    accepted_units(regs, units, mem);
    uint32_t va = reg(regs, MALI_PP_FRAME_RENDER_LIST);
    bool in_tile = false;
    unsigned x = 0, y = 0;
    char text[96];
    for (unsigned n = 0; n < MALI_PP_MAX_COMMANDS; n++, va += 8) {
        uint8_t command[8];
        if (!mem->read(mem->opaque, va, command, sizeof(command))) {
            snprintf(text, sizeof(text), "render list: 0x%08x not mapped", va);
            say(mem, text);
            return stats;
        }
        uint32_t low = command[0] | command[1] << 8 | command[2] << 16 | (uint32_t)command[3] << 24;
        uint32_t high = command[4] | command[5] << 8 | command[6] << 16 | (uint32_t)command[7] << 24;
        if ((high & MALI_PP_CMD_TILE_MASK) == MALI_PP_CMD_TILE || high == MALI_PP_CMD_END) {
            if (in_tile && write_tile(regs, units, x, y, mem)) {
                stats.tiles++;
            }
            in_tile = high != MALI_PP_CMD_END;
            x = high & 0xff;
            y = (high >> 8) & 0xff;
            if (!in_tile) {
                stats.ended = true;
                return stats;
            }
        } else if (high == MALI_PP_CMD_CALL) {
            stats.calls++;
        } else {
            snprintf(text, sizeof(text), "render list: unknown command 0x%08x 0x%08x at 0x%08x", high, low, va);
            say(mem, text);
            return stats;
        }
    }
    snprintf(text, sizeof(text), "render list: no end within %u commands", MALI_PP_MAX_COMMANDS);
    say(mem, text);
    return stats;
}
