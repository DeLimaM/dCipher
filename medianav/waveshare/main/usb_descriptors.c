/* USB descriptors of the key: one configuration, one mass storage interface (bulk only, full speed). */
#include "tusb.h"

#define VID 0x303A /* Espressif */
#define PID 0x4002 /* TinyUSB's convention for a device with mass storage only */

enum { STRING_LANGUAGE, STRING_MANUFACTURER, STRING_PRODUCT, STRING_SERIAL, STRING_INTERFACE };

static const tusb_desc_device_t device = {
    .bLength = sizeof(tusb_desc_device_t),
    .bDescriptorType = TUSB_DESC_DEVICE,
    .bcdUSB = 0x0200,
    .bDeviceClass = 0,
    .bDeviceSubClass = 0,
    .bDeviceProtocol = 0,
    .bMaxPacketSize0 = CFG_TUD_ENDPOINT0_SIZE,
    .idVendor = VID,
    .idProduct = PID,
    .bcdDevice = 0x0100,
    .iManufacturer = STRING_MANUFACTURER,
    .iProduct = STRING_PRODUCT,
    .iSerialNumber = STRING_SERIAL,
    .bNumConfigurations = 1,
};

#define CONFIG_LENGTH (TUD_CONFIG_DESC_LEN + TUD_MSC_DESC_LEN)

static const uint8_t configuration[] = {
    TUD_CONFIG_DESCRIPTOR(1, 1, 0, CONFIG_LENGTH, 0, 100),
    TUD_MSC_DESCRIPTOR(0, STRING_INTERFACE, 0x01, 0x81, 64),
};

static const char *const strings[] = {
    [STRING_MANUFACTURER] = "dCipher",
    [STRING_PRODUCT] = "MediaNav values key",
    [STRING_SERIAL] = "DCK00001",
    [STRING_INTERFACE] = "values key",
};

const uint8_t *tud_descriptor_device_cb(void)
{
    return (const uint8_t *)&device;
}

const uint8_t *tud_descriptor_configuration_cb(uint8_t index)
{
    (void)index;
    return configuration;
}

const uint16_t *tud_descriptor_string_cb(uint8_t index, uint16_t language)
{
    (void)language;
    static uint16_t text[32];
    unsigned count;
    if (index == STRING_LANGUAGE) {
        text[1] = 0x0409;
        count = 1;
    } else if (index < sizeof strings / sizeof strings[0] && strings[index]) {
        const char *s = strings[index];
        for (count = 0; s[count] && count < 31; count++)
            text[1 + count] = (uint8_t)s[count];
    } else {
        return NULL;
    }
    text[0] = (uint16_t)(TUSB_DESC_STRING << 8 | (2 * count + 2));
    return text;
}
