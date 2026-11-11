#include "board.h"

#include <stdio.h>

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

#include <string.h>

#include "driver/i2c_master.h"
#include "driver/rtc_io.h"
#include "driver/uart.h"
#include "esp_adc/adc_cali.h"
#include "esp_adc/adc_cali_scheme.h"
#include "esp_adc/adc_oneshot.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "hal/usb_serial_jtag_ll.h"
#include "tripsleep.h"

/* TJA1044 : 1 = veille (tirage R66 de 51 kΩ au 3V3, donc veille dès la mise sous tension), 0 = actif. */
#define CAN_STB_GPIO GPIO_NUM_38
/* Reset de la puce OBD (OBD_NRST au schéma), actif bas, en drain ouvert comme wican-fw. La puce partage CAN-H/CAN-L
 * avec le TWAI ; son transceiver est sur les pages 1-2 du schéma, non publiées. État choisi par Kconfig
 * (DCIPHER_WICAN_OBD_CHIP, défaut : reset, elle ne peut alors rien acquitter). Le 10/11 sur la voiture, contact mis :
 * réception identique en reset et en marche (12 990 / 12 978 trames en 10 s, mêmes indicateurs). */
#define OBD_NRST_GPIO GPIO_NUM_41
/* « POWER DOWN » au schéma, OBD_SLEEP_PIN dans wican-fw : 1 en marche, 0 avant sa veille. Rôle exact inconnu :
 * gardé à l'état de marche de wican-fw, et mis à 0 en veille comme lui (board_obd_chip_sleep). */
#define OBD_SLEEP_GPIO GPIO_NUM_9
/* État de la puce OBD (OBD_READY_PIN de wican-fw) : **0 = en marche, 1 = endormie**. Le commentaire de son hw_config.h
 * dit l'inverse (« High = Active »), son code non : elm327.h pose ELM327_READY = 0 et ELM327_SLEEP = 1, et sa veille
 * rendort la puce quand elle lit 0. Vérifié le 11/11 (XO) : à 0 la puce répond à ATI ; à 1, 550 ms après STSLEEP0,
 * elle ne répond plus (UART_WAKE est coupé) et n'émet rien. À 0 aussi tant que NRST la tient. Jusqu'à auto-15, lue à
 * l'envers : la puce endormie passait pour réveillée et finissait en reset. */
#define OBD_READY_GPIO GPIO_NUM_7
#define OBD_READY_TIMEOUT_MS 2000  /* elm327_init : dix lectures à 200 ms avant de renoncer */
#define OBD_ASLEEP_TIMEOUT_MS 3000 /* mesuré : 550 ms avec POWER DOWN à 0, 2 110 ms à 1 */
/* UART1 vers la puce OBD (elm327.c de wican-fw) : TX = GPIO16, RX = GPIO15, 8N1. 2 Mbit/s, inscrits dans la puce par
 * wican-fw (STSBR puis STWBR) ; 115 200 d'origine, essayés ensuite comme lui. */
#define OBD_UART UART_NUM_1
#define OBD_UART_TX GPIO_NUM_16
#define OBD_UART_RX GPIO_NUM_15
#define OBD_BAUD 2000000
#define OBD_BAUD_DEFAULT 115200
#define OBD_UART_TIMEOUT_MS 1500 /* UART_TIMEOUT_MS + 300 de wican-fw */
/* Tension batterie (sleep_mode.c de wican-fw) : GPIO4 = ADC1 canal 3, atténuation 6 dB, 8 lectures calibrées. */
#define BATTERY_ADC_CHANNEL ADC_CHANNEL_3
#define BATTERY_ADC_ATTEN ADC_ATTEN_DB_6
#define BATTERY_SAMPLES 8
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

static i2c_master_dev_handle_t s_led;
static int s_led_level[3] = {-1, -1, -1}; /* dernier niveau écrit, par couleur */

void board_early_init(void)
{
    board_can_tx_recessive();
    output(CAN_STB_GPIO, GPIO_MODE_OUTPUT, 1);
    output(OBD_NRST_GPIO, GPIO_MODE_OUTPUT_OD, OBD_NRST_LEVEL);
    /* Tenues pendant la veille (board_obd_chip_sleep), et gpio_reset_pin ne lève pas un gpio_hold. */
    gpio_hold_dis(OBD_SLEEP_GPIO);
    gpio_hold_dis(OBD_READY_GPIO);
    output(OBD_SLEEP_GPIO, GPIO_MODE_OUTPUT, OBD_SLEEP_LEVEL);
    gpio_reset_pin(OBD_READY_GPIO);
    gpio_set_direction(OBD_READY_GPIO, GPIO_MODE_INPUT);
    gpio_pullup_dis(OBD_READY_GPIO); /* gpio_reset_pin l'active : on ne garde que le tirage bas de wican-fw */
    gpio_pulldown_en(OBD_READY_GPIO);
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

void board_led_rgb(uint8_t r, uint8_t g, uint8_t b)
{
    /* Appelée toutes les 25 ms : on n'écrit sur l'I2C qu'aux changements. */
    const uint8_t level[3] = {r, g, b};
    for (uint8_t i = 0; i < 3; i++) {
        if (s_led_level[i] != level[i] && led_write(AW2023_PWM0 + i, level[i])) {
            s_led_level[i] = level[i];
        }
    }
}

/* ----------------------------------------------------------------- veille ---- */

static adc_oneshot_unit_handle_t s_adc;
static adc_cali_handle_t s_cali;
static bool s_adc_ready;
static bool s_uart_ready;
static char s_obd_rsp[24]; /* dernière réponse à STSLEEP0, lisible */

static bool battery_adc_init(void)
{
    adc_oneshot_unit_init_cfg_t unit = {.unit_id = ADC_UNIT_1, .ulp_mode = ADC_ULP_MODE_DISABLE};
    adc_oneshot_chan_cfg_t chan = {.atten = BATTERY_ADC_ATTEN, .bitwidth = ADC_BITWIDTH_DEFAULT};
    if (adc_oneshot_new_unit(&unit, &s_adc) != ESP_OK ||
        adc_oneshot_config_channel(s_adc, BATTERY_ADC_CHANNEL, &chan) != ESP_OK) {
        return false;
    }
    adc_cali_curve_fitting_config_t cali = {
        .unit_id = ADC_UNIT_1, .chan = BATTERY_ADC_CHANNEL, .atten = BATTERY_ADC_ATTEN, .bitwidth = ADC_BITWIDTH_DEFAULT};
    if (adc_cali_create_scheme_curve_fitting(&cali, &s_cali) != ESP_OK) {
        s_cali = NULL; /* comme wican-fw : sans calibration, brut × 3300 / 4095 */
    }
    return true;
}

bool board_battery_mv(uint32_t *mv)
{
    if (!s_adc_ready && !(s_adc_ready = battery_adc_init())) {
        return false;
    }
    uint32_t sum = 0, n = 0;
    for (int i = 0; i < BATTERY_SAMPLES; i++) {
        int raw = 0, v = 0;
        if (adc_oneshot_read(s_adc, BATTERY_ADC_CHANNEL, &raw) != ESP_OK || raw < 0 || raw >= 4096) {
            continue;
        }
        if (s_cali != NULL) {
            if (adc_cali_raw_to_voltage(s_cali, raw, &v) != ESP_OK) {
                continue;
            }
        } else {
            v = raw * 3300 / 4095;
        }
        sum += (uint32_t)v;
        n++;
    }
    if (n == 0) {
        return false;
    }
    *mv = ts_battery_mv(sum, n);
    return true;
}

/* Lit jusqu'au motif ou au délai (uart_read_until_pattern de wican-fw). */
static bool obd_read_until(char *buf, size_t size, const char *pattern, int timeout_ms)
{
    size_t len = 0;
    buf[0] = '\0';
    int64_t end = esp_timer_get_time() + (int64_t)timeout_ms * 1000;
    while (len + 1 < size && esp_timer_get_time() < end) {
        int r = uart_read_bytes(OBD_UART, buf + len, (uint32_t)(size - 1 - len), pdMS_TO_TICKS(20));
        if (r > 0) {
            len += (size_t)r;
            buf[len] = '\0';
            if (strstr(buf, pattern) != NULL) {
                return true;
            }
        }
    }
    return false;
}

/* Réponse brute rendue lisible : \r → |, le reste hors ASCII → . */
static size_t obd_show(char *out, size_t size, const char *label, const char *rsp)
{
    size_t n = (size_t)snprintf(out, size, " %s %u '", label, (unsigned)strlen(rsp));
    for (const char *c = rsp; *c != '\0' && n + 3 < size; c++) {
        out[n++] = *c == '\r' ? '|' : (*c >= 32 && *c < 127 && *c != '\'') ? *c : '.';
    }
    if (n + 2 < size) {
        out[n++] = '\'';
    }
    out[n] = '\0';
    return n;
}

static bool obd_command(const char *cmd, char *rsp, size_t size)
{
    uart_flush_input(OBD_UART);
    uart_write_bytes(OBD_UART, cmd, strlen(cmd));
    return obd_read_until(rsp, size, "\r>", OBD_UART_TIMEOUT_MS);
}

static bool obd_sleep_command(void)
{
    char rsp[100];
    bool ok = obd_command("STSLEEP0\r", rsp, sizeof(rsp)) && strstr(rsp, "OK") != NULL;
    obd_show(s_obd_rsp, sizeof(s_obd_rsp), "", rsp);
    return ok;
}

/* Délai avant que la broche d'état prenne ce niveau (0 en marche, 1 endormie), en ms ; -1 au-delà de timeout_ms. */
static int obd_wait_state(int level, int timeout_ms)
{
    for (int waited = 0; waited <= timeout_ms; waited += 10) {
        if (gpio_get_level(OBD_READY_GPIO) == level) {
            return waited;
        }
        vTaskDelay(pdMS_TO_TICKS(10));
    }
    return -1;
}

static bool obd_uart_init(void)
{
    if (!s_uart_ready) {
        uart_config_t cfg = {
            .baud_rate = OBD_BAUD,
            .data_bits = UART_DATA_8_BITS,
            .parity = UART_PARITY_DISABLE,
            .stop_bits = UART_STOP_BITS_1,
            .flow_ctrl = UART_HW_FLOWCTRL_DISABLE,
            .source_clk = UART_SCLK_DEFAULT,
        };
        s_uart_ready = uart_driver_install(OBD_UART, 512, 0, 0, NULL, 0) == ESP_OK &&
                       uart_param_config(OBD_UART, &cfg) == ESP_OK &&
                       uart_set_pin(OBD_UART, OBD_UART_TX, OBD_UART_RX, UART_PIN_NO_CHANGE, UART_PIN_NO_CHANGE) == ESP_OK;
    }
    return s_uart_ready;
}

/* Impulsion de reset (elm327_hardreset_chip) : sort la puce du reset où notre firmware la tient, et c'est la seule
 * façon de la réveiller, son réveil par l'UART étant coupé (STSLCS). */
static void obd_restart(void)
{
    uart_flush_input(OBD_UART);
    gpio_set_level(OBD_NRST_GPIO, 0);
    vTaskDelay(pdMS_TO_TICKS(5));
    gpio_set_level(OBD_NRST_GPIO, 1);
}

/* elm327_sleep : POWER DOWN à 0 et broche d'état tirée bas, tenues pendant la veille. */
static void obd_sleep_pins(void)
{
    gpio_sleep_set_pull_mode(OBD_SLEEP_GPIO, GPIO_PULLDOWN_ONLY);
    gpio_set_level(OBD_SLEEP_GPIO, 0);
    gpio_pulldown_en(OBD_SLEEP_GPIO);
    rtc_gpio_pulldown_en(OBD_SLEEP_GPIO);
    gpio_hold_en(OBD_SLEEP_GPIO);
    gpio_sleep_set_pull_mode(OBD_READY_GPIO, GPIO_PULLDOWN_ONLY);
    rtc_gpio_pulldown_en(OBD_READY_GPIO);
    gpio_pulldown_en(OBD_READY_GPIO);
    gpio_hold_en(OBD_READY_GPIO);
}

int board_obd_chip_sleep(void)
{
    snprintf(s_obd_rsp, sizeof(s_obd_rsp), " no-uart");
    bool ok = false;
    if (obd_uart_init()) {
        char banner[100];
        obd_restart();
        obd_read_until(banner, sizeof(banner), "\r>", OBD_UART_TIMEOUT_MS);
        obd_wait_state(0, OBD_READY_TIMEOUT_MS);
        ok = obd_sleep_command();
        if (!ok) { /* elm327_set_baudrate : vitesse d'origine si la puce ne répond pas à 2 Mbit/s */
            uart_set_baudrate(OBD_UART, OBD_BAUD_DEFAULT);
            ok = obd_sleep_command();
            uart_set_baudrate(OBD_UART, OBD_BAUD);
        }
    }
    obd_sleep_pins();
    int asleep_ms = ok ? obd_wait_state(1, OBD_ASLEEP_TIMEOUT_MS) : -1;
    if (asleep_ms < 0) {
        gpio_set_level(OBD_NRST_GPIO, 0); /* pas endormie : de nouveau en reset, l'état connu */
    }
    return asleep_ms;
}

bool board_obd_chip_asleep(void)
{
    return gpio_get_level(OBD_READY_GPIO) == 1;
}

void board_obd_chip_last(char *rsp, size_t size)
{
    snprintf(rsp, size, "%s", s_obd_rsp);
}

void board_obd_chip_reset(void)
{
    gpio_set_level(OBD_NRST_GPIO, 0);
}

size_t board_obd_chip_probe(char *out, size_t size)
{
    char rsp[64];
    int before = gpio_get_level(OBD_READY_GPIO);
    if (!obd_uart_init()) {
        return (size_t)snprintf(out, size, "XO no-uart\r");
    }
    /* Broche d'état suivie 1,5 s après la sortie du reset, sans rien envoyer : « instant:niveau » à chaque front. */
    size_t n = (size_t)snprintf(out, size, "XO state-before %d boot", before);
    obd_restart();
    int64_t t0 = esp_timer_get_time();
    for (int level = -1, edges = 0, t = 0; t < 1500; t = (int)((esp_timer_get_time() - t0) / 1000)) {
        int now = gpio_get_level(OBD_READY_GPIO);
        if (now != level && edges < 8) {
            n += (size_t)snprintf(out + n, size - n, " %d:%d", t, now);
            level = now;
            edges++;
        }
        vTaskDelay(1);
    }
    obd_read_until(rsp, sizeof(rsp), "\r>", OBD_UART_TIMEOUT_MS);
    n += obd_show(out + n, size - n, "banner", rsp);
    obd_command("ATI\r", rsp, sizeof(rsp));
    n += obd_show(out + n, size - n, "ati", rsp);
    obd_command("VTVERS\r", rsp, sizeof(rsp));
    n += obd_show(out + n, size - n, "vtvers", rsp);
    char cfg[400];
    obd_command("STSLCS\r", cfg, sizeof(cfg)); /* état de la veille de la puce, lecture seule */
    n += obd_show(out + n, size - n, "stslcs", cfg);
    /* La séquence de la veille, carte éveillée : endormissement, état 5 s plus tard, ATI (sans réponse si elle dort),
     * puis un second endormissement, POWER DOWN déjà tenu à 0 comme lors d'un nouvel essai. */
    int asleep_ms = board_obd_chip_sleep();
    vTaskDelay(pdMS_TO_TICKS(5000));
    int held = gpio_get_level(OBD_READY_GPIO);
    obd_command("ATI\r", rsp, sizeof(rsp));
    n += (size_t)snprintf(out + n, size - n, " sleep%s asleep-ms %d state-5s %d", s_obd_rsp, asleep_ms, held);
    n += obd_show(out + n, size - n, "ati-asleep", rsp);
    n += (size_t)snprintf(out + n, size - n, " state-after-ati %d", gpio_get_level(OBD_READY_GPIO));
    n += (size_t)snprintf(out + n, size - n, " resleep-ms %d", board_obd_chip_sleep());
    /* Retour à l'état de marche normal : broches libérées, POWER DOWN à son niveau de marche, puce en reset. */
    gpio_hold_dis(OBD_SLEEP_GPIO);
    gpio_hold_dis(OBD_READY_GPIO);
    gpio_set_level(OBD_SLEEP_GPIO, OBD_SLEEP_LEVEL);
    gpio_set_level(OBD_NRST_GPIO, OBD_NRST_LEVEL);
    if (n + 2 < size) {
        out[n++] = '\r';
        out[n] = '\0';
    }
    return n;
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

void board_led_rgb(uint8_t r, uint8_t g, uint8_t b)
{
    gpio_set_level(LED_GPIO, (r | g | b) != 0 ? 0 : 1);
}

bool board_battery_mv(uint32_t *mv)
{
    (void)mv;
    return false; /* pas de mesure de tension : pas de veille (BOARD_HAS_SLEEP) */
}

int board_obd_chip_sleep(void)
{
    return -1;
}

bool board_obd_chip_asleep(void)
{
    return false;
}

size_t board_obd_chip_probe(char *out, size_t size)
{
    return (size_t)snprintf(out, size, "XO none\r");
}

void board_obd_chip_last(char *rsp, size_t size)
{
    snprintf(rsp, size, "none");
}

void board_obd_chip_reset(void)
{
}

#endif
