/*
 * The Waveshare ESP32-S3-RS485-CAN board as the MediaNav's USB key (../../key/key_usb.h) on its native USB
 * (GPIO19/20): the values come from the raw bus the WiCAN sends over ESP-NOW (link.h). The board's own CAN
 * transceiver is not used.
 */
#include "esp_log.h"
#include "key_usb.h"
#include "link.h"
#include "nvs_flash.h"

static const char *TAG = "medianav-key";

void app_main(void)
{
    esp_err_t err = nvs_flash_init();
    if (err == ESP_ERR_NVS_NO_FREE_PAGES || err == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        nvs_flash_erase();
        err = nvs_flash_init();
    }
    if (err != ESP_OK)
        ESP_LOGE(TAG, "NVS: %s, sessions not kept", esp_err_to_name(err));
    if (key_usb_start(NULL))
        link_start(); /* after the USB: the unit sees the key as early as before */
}
