#include "board.h"

#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

static void output(gpio_num_t pin, gpio_mode_t mode, int level)
{
    gpio_reset_pin(pin);
    /* Niveau posé avant d'activer la sortie : jusqu'au 10/11, TX passait en sortie puis à 1, avec une impulsion
     * dominante possible entre les deux. */
    gpio_set_level(pin, level);
    gpio_set_direction(pin, mode);
}

void board_can_tx_recessive(void)
{
    output(BOARD_CAN_TX, GPIO_MODE_OUTPUT, 1);
}

#if CONFIG_DCIPHER_BOARD_WICAN_PRO

#include "driver/i2c_master.h"
#include "esp_system.h"
#include "hal/usb_serial_jtag_ll.h"

/* TJA1044 : 1 = veille (tirage R66 de 51 kΩ au 3V3, donc veille dès la mise sous tension), 0 = actif. */
#define CAN_STB_GPIO GPIO_NUM_38
/* Reset de la puce OBD (OBD_NRST au schéma), actif bas, en drain ouvert comme wican-fw. La puce partage CAN-H/CAN-L
 * avec le TWAI ; son transceiver est sur les pages 1-2 du schéma, non publiées. État choisi par Kconfig
 * (DCIPHER_WICAN_OBD_CHIP, défaut : reset, elle ne peut alors rien acquitter). Le 10/11 sur la voiture, contact mis :
 * réception identique en reset et en marche (12 990 / 12 978 trames en 10 s, mêmes indicateurs). */
#define OBD_NRST_GPIO GPIO_NUM_41
/* « POWER DOWN » au schéma, OBD_SLEEP_PIN dans wican-fw : 1 en marche, 0 avant sa veille. Rôle exact inconnu :
 * gardé à l'état de marche de wican-fw. */
#define OBD_SLEEP_GPIO GPIO_NUM_9
#define OBD_LED_EN_GPIO GPIO_NUM_42 /* 0, comme wican-fw */
#if CONFIG_DCIPHER_WICAN_OBD_CHIP_RESET
#define OBD_NRST_LEVEL 0
#else
#define OBD_NRST_LEVEL 1
#endif
#if CONFIG_DCIPHER_WICAN_OBD_CHIP_SLEEP
#define OBD_SLEEP_LEVEL 0
#else
#define OBD_SLEEP_LEVEL 1
#endif
/* SEL du commutateur USB PI3USB102E (tirage R85 de 51 kΩ à la masse) : au reset, l'USB-C va au CH342F (UART0, flash
 * avec reset automatique) ; USB_SEL_ESP le donne à l'USB-Serial-JTAG de l'ESP32, que le pont slcan utilise. */
#define USB_SEL_GPIO GPIO_NUM_11
#define USB_SEL_ESP 1
/* D+ et D− tirés à la masse pendant la bascule : sans cela, l'USB natif garde D+ haut, l'hôte ne voit aucune
 * déconnexion et continue de parler au CH342, qui ne répond plus (EPROTO, vu le 10/11). */
#define USB_SWITCH_DISCONNECT_MS 250
/* Démarrage à froid : l'USB-C reste au CH342F pendant ce délai, pour qu'esptool reprenne toujours la main
 * (tools/wican_secours.py), quoi que fasse la suite du firmware. Ajouté le 10/11 après un firmware devenu injoignable. */
#define USB_RESCUE_WINDOW_MS 3000
#define I2C_SDA_GPIO GPIO_NUM_5
#define I2C_SCL_GPIO GPIO_NUM_6
#define I2C_HZ 200000
#define I2C_TIMEOUT_MS 20
/* AW2023 (led.c de wican-fw) : PWM0 = rouge, PWM1 = vert, PWM2 = bleu. */
#define AW2023_ADDR 0x45
#define AW2023_RSTR 0x00
#define AW2023_GCR1 0x01
#define AW2023_LCTR 0x30
#define AW2023_LCFG0 0x31
#define AW2023_PWM0 0x34
#define LED_GREEN 1
#define LED_LEVEL 200

static i2c_master_dev_handle_t s_led;
static int s_led_on = -1;

void board_early_init(void)
{
    board_can_tx_recessive();
    output(CAN_STB_GPIO, GPIO_MODE_OUTPUT, 1);
    output(OBD_NRST_GPIO, GPIO_MODE_OUTPUT_OD, OBD_NRST_LEVEL);
    output(OBD_SLEEP_GPIO, GPIO_MODE_OUTPUT, OBD_SLEEP_LEVEL);
    output(OBD_LED_EN_GPIO, GPIO_MODE_OUTPUT, 0);
    /* Après un reset logiciel ou par l'USB-Serial-JTAG, gpio_hold garde l'USB-C sur l'ESP32 : pas de fenêtre. */
    esp_reset_reason_t why = esp_reset_reason();
    if (why == ESP_RST_POWERON || why == ESP_RST_EXT || why == ESP_RST_BROWNOUT || why == ESP_RST_UNKNOWN) {
        vTaskDelay(pdMS_TO_TICKS(USB_RESCUE_WINDOW_MS));
    }
    usb_serial_jtag_pull_override_vals_t detached = {.dp_pd = true, .dm_pd = true};
    usb_serial_jtag_ll_phy_enable_pull_override(&detached);
    output(USB_SEL_GPIO, GPIO_MODE_OUTPUT, USB_SEL_ESP);
    /* Maintenu à travers les resets logiciels et celui que déclenche esptool par l'USB-Serial-JTAG : le mode
     * téléchargement reste sur le même port, comme sur la Waveshare. Une coupure d'alimentation (ou EN) rend l'USB-C
     * au CH342F (vérifié le 10/11 : flash par l'USB natif réussi). */
    gpio_hold_en(USB_SEL_GPIO);
    vTaskDelay(pdMS_TO_TICKS(USB_SWITCH_DISCONNECT_MS));
    /* D+ tiré au 3V3 et forçage laissé actif : l'hôte voit un nouveau périphérique. Le 10/11, lever seulement le forçage
     * laissait D+ sans tirage : l'USB natif n'apparaissait plus. */
    usb_serial_jtag_pull_override_vals_t attached = {.dp_pu = true};
    usb_serial_jtag_ll_phy_enable_pull_override(&attached);
}

void board_transceiver(bool active)
{
    gpio_set_level(CAN_STB_GPIO, active ? 0 : 1);
}

static bool led_write(uint8_t reg, uint8_t value)
{
    uint8_t buf[2] = {reg, value};
    return s_led != NULL && i2c_master_transmit(s_led, buf, sizeof(buf), I2C_TIMEOUT_MS) == ESP_OK;
}

void board_led_init(void)
{
    i2c_master_bus_config_t bus_cfg = {
        .i2c_port = I2C_NUM_0,
        .sda_io_num = I2C_SDA_GPIO,
        .scl_io_num = I2C_SCL_GPIO,
        .clk_source = I2C_CLK_SRC_DEFAULT,
        .glitch_ignore_cnt = 7,
    };
    i2c_master_bus_handle_t bus;
    i2c_device_config_t dev_cfg = {
        .dev_addr_length = I2C_ADDR_BIT_LEN_7,
        .device_address = AW2023_ADDR,
        .scl_speed_hz = I2C_HZ,
    };
    if (i2c_new_master_bus(&bus_cfg, &bus) != ESP_OK || i2c_master_bus_add_device(bus, &dev_cfg, &s_led) != ESP_OK) {
        s_led = NULL;
        return; /* LED absente : le firmware tourne sans */
    }
    bool ok = led_write(AW2023_RSTR, 0x55); /* reset logiciel */
    vTaskDelay(pdMS_TO_TICKS(2));
    ok = ok && led_write(AW2023_GCR1, 0x01); /* puce activée */
    vTaskDelay(pdMS_TO_TICKS(2));
    ok = ok && led_write(AW2023_LCTR, 0x07); /* trois LED actives, en PWM manuel */
    for (uint8_t i = 0; ok && i < 3; i++) {
        ok = led_write(AW2023_LCFG0 + i, 0x03) && led_write(AW2023_PWM0 + i, 0); /* courant de wican-fw, éteinte */
    }
    if (!ok) {
        s_led = NULL;
    }
}

void board_led(bool on)
{
    /* Appelée toutes les 25 ms : on n'écrit sur l'I2C qu'aux changements. */
    if (s_led_on == (int)on) {
        return;
    }
    if (led_write(AW2023_PWM0 + LED_GREEN, on ? LED_LEVEL : 0)) {
        s_led_on = on;
    }
}

#else /* Waveshare ESP32-S3-RS485-CAN */

/* LED verte « RS485 » : anode au 3V3, cathode sur TXD1 (schéma lu le 08/11). 0 l'allume. Le port RS485 ne sert pas :
 * RS485_EN reste à 0, le transceiver n'émet jamais. */
#define LED_GPIO GPIO_NUM_17
#define RS485_EN_GPIO GPIO_NUM_21

void board_early_init(void)
{
    board_can_tx_recessive();
}

void board_transceiver(bool active)
{
    (void)active; /* TJA1051T/3 sans broche de veille câblée */
}

void board_led_init(void)
{
    output(RS485_EN_GPIO, GPIO_MODE_OUTPUT, 0);
    output(LED_GPIO, GPIO_MODE_OUTPUT, 1);
}

void board_led(bool on)
{
    gpio_set_level(LED_GPIO, on ? 0 : 1);
}

#endif
