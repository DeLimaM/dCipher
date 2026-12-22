/* CPU load of the recorder (tripcpu.h for the figures, board_cpu_start for the readings). */
#include "cpu_load.h"

#include <stdatomic.h>

#include "auto_mode_internal.h"
#include "board.h"
#include "esp_attr.h"
#include "freertos/FreeRTOS.h"
#include "medianav_key.h"
#include "tripcpu.h"

static tcpu_t s_cpu; /* under s_lock: written by the esp_timer task, read by the network task */
static portMUX_TYPE s_lock = portMUX_INITIALIZER_UNLOCKED;
static atomic_bool s_link;

static void on_reading(const tcpu_reading_t r[TCPU_CORES])
{
    bool link = atomic_load(&s_link);
    tcpu_phase_t phase = link ? TCPU_LINK : am_capturing ? TCPU_CAPTURE : TCPU_OTHER;
    uint32_t frames = am_stats.frames;
    portENTER_CRITICAL(&s_lock);
    tcpu_sample(&s_cpu, phase, r, frames);
    portEXIT_CRITICAL(&s_lock);
    medianav_key_cpu(r);
}

void cpu_load_start(void)
{
    tcpu_init(&s_cpu);
    board_cpu_start(on_reading);
}

void cpu_load_set_link(bool in_link)
{
    atomic_store(&s_link, in_link);
}

size_t cpu_load_status_json(char *out, size_t size)
{
    static EXT_RAM_BSS_ATTR tcpu_t copy; /* network task only */
    portENTER_CRITICAL(&s_lock);
    copy = s_cpu;
    portEXIT_CRITICAL(&s_lock);
    return tcpu_json(out, size, &copy);
}
