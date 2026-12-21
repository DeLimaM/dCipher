/* Wi-Fi station and HTTP requests to the NAS (board.h). The tunnel to the NAS is in board_tunnel.c. */
#include <stdio.h>
#include <string.h>

#include "board.h"
#include "esp_event.h"
#include "esp_http_client.h"
#include "esp_netif.h"
#include "esp_wifi.h"
#include "freertos/event_groups.h"

#define SCAN_MAX_AP 32
#define HTTP_TIMEOUT_MS 15000
#define WIFI_GOT_IP BIT0
#define WIFI_FAILED BIT1

static EventGroupHandle_t s_wifi_events;

/* ------------------------------------------------------------------------------------------------- Wi-Fi ---- */

static void wifi_event(void *arg, esp_event_base_t base, int32_t id, void *data)
{
    (void)arg;
    (void)data;
    if (base == WIFI_EVENT && id == WIFI_EVENT_STA_DISCONNECTED) {
        xEventGroupSetBits(s_wifi_events, WIFI_FAILED);
    } else if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP) {
        xEventGroupSetBits(s_wifi_events, WIFI_GOT_IP);
    }
}

void board_wifi_start(void)
{
    s_wifi_events = xEventGroupCreate();
    esp_netif_init();
    esp_event_loop_create_default();
    esp_netif_create_default_wifi_sta();
    wifi_init_config_t init = WIFI_INIT_CONFIG_DEFAULT();
    esp_wifi_init(&init);
    esp_wifi_set_storage(WIFI_STORAGE_RAM);
    esp_event_handler_register(WIFI_EVENT, WIFI_EVENT_STA_DISCONNECTED, wifi_event, NULL);
    esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP, wifi_event, NULL);
    esp_wifi_set_mode(WIFI_MODE_STA);
    esp_wifi_start();
    /* Radio always awake while on: with power save, each reply of the NAS waits for the next beacon after the board
     * dozed off, a delay at every round trip of the upload. The Wi-Fi only runs while the board is on the network. */
    esp_wifi_set_ps(WIFI_PS_NONE);
}

void board_wifi_stop(void)
{
    esp_wifi_stop();
}

int board_wifi_scan(tn_ap_t *aps, size_t max)
{
    static wifi_ap_record_t records[SCAN_MAX_AP];
    wifi_scan_config_t scan = {.show_hidden = false};
    uint16_t count = (uint16_t)(max < SCAN_MAX_AP ? max : SCAN_MAX_AP);
    if (esp_wifi_scan_start(&scan, true) != ESP_OK || esp_wifi_scan_get_ap_records(&count, records) != ESP_OK) {
        return -1;
    }
    for (uint16_t i = 0; i < count; i++) {
        memcpy(aps[i].ssid, records[i].ssid, TN_SSID_SIZE);
        aps[i].ssid[TN_SSID_SIZE - 1] = '\0';
        aps[i].rssi = records[i].rssi;
    }
    return count;
}

bool board_wifi_probe(const char *ssid)
{
    wifi_scan_config_t directed = {.ssid = (uint8_t *)ssid};
    uint16_t found = 0;
    bool seen = esp_wifi_scan_start(&directed, true) == ESP_OK && esp_wifi_scan_get_ap_num(&found) == ESP_OK &&
                found > 0;
    esp_wifi_clear_ap_list();
    return seen;
}

bool board_wifi_connect(const char *ssid, const char *pass, uint32_t timeout_ms)
{
    wifi_config_t wc = {0};
    /* Wi-Fi fields without a mandatory terminating zero: bounded copy, no snprintf. */
    memcpy(wc.sta.ssid, ssid, strnlen(ssid, sizeof(wc.sta.ssid)));
    memcpy(wc.sta.password, pass, strnlen(pass, sizeof(wc.sta.password)));
    xEventGroupClearBits(s_wifi_events, WIFI_GOT_IP | WIFI_FAILED);
    esp_wifi_set_config(WIFI_IF_STA, &wc);
    if (esp_wifi_connect() != ESP_OK) {
        return false;
    }
    EventBits_t bits =
        xEventGroupWaitBits(s_wifi_events, WIFI_GOT_IP | WIFI_FAILED, pdFALSE, pdFALSE, pdMS_TO_TICKS(timeout_ms));
    return (bits & WIFI_GOT_IP) != 0;
}

bool board_wifi_lost(void)
{
    return (xEventGroupGetBits(s_wifi_events) & WIFI_FAILED) != 0;
}

void board_wifi_disconnect(void)
{
    esp_wifi_disconnect();
}

int board_wifi_rssi(void)
{
    int rssi = 0;
    esp_wifi_sta_get_rssi(&rssi);
    return rssi;
}

/* -------------------------------------------------------------------------------------------------- HTTP ---- */

static esp_http_client_handle_t client(board_http_t *h)
{
    return (esp_http_client_handle_t)h;
}

static void end(board_http_t *h)
{
    esp_http_client_close(client(h));
    esp_http_client_cleanup(client(h));
}

board_http_t *board_http_new(const char *url, board_http_method_t method, const char *token)
{
    static const esp_http_client_method_t METHODS[] = {
        [BOARD_HTTP_GET] = HTTP_METHOD_GET, [BOARD_HTTP_PUT] = HTTP_METHOD_PUT, [BOARD_HTTP_POST] = HTTP_METHOD_POST};
    esp_http_client_config_t hc = {.url = url, .method = METHODS[method], .timeout_ms = HTTP_TIMEOUT_MS};
    esp_http_client_handle_t c = esp_http_client_init(&hc);
    if (c != NULL) {
        char auth[100];
        snprintf(auth, sizeof(auth), "Bearer %s", token);
        esp_http_client_set_header(c, "Authorization", auth);
    }
    return (board_http_t *)c;
}

void board_http_set_timeout(board_http_t *h, uint32_t ms)
{
    esp_http_client_set_timeout_ms(client(h), (int)ms);
}

void board_http_set_header(board_http_t *h, const char *name, const char *value)
{
    esp_http_client_set_header(client(h), name, value);
}

int board_http_get_text(board_http_t *h, char *out, size_t size, int *len)
{
    esp_http_client_handle_t c = client(h);
    *len = -1;
    bool ok = esp_http_client_open(c, 0) == ESP_OK;
    int64_t length = ok ? esp_http_client_fetch_headers(c) : -1;
    int status = ok ? esp_http_client_get_status_code(c) : -1;
    if (status == 200 && length > 0 && length <= (int64_t)size) {
        int got_all = 0;
        while (got_all < length) {
            int got = esp_http_client_read(c, out + got_all, (int)length - got_all);
            if (got <= 0) {
                break;
            }
            got_all += got;
        }
        *len = got_all == length ? got_all : -1;
    }
    end(h);
    return status;
}

bool board_http_get_ok(board_http_t *h, char *out, size_t size)
{
    esp_http_client_handle_t c = client(h);
    bool ok = esp_http_client_open(c, 0) == ESP_OK && esp_http_client_fetch_headers(c) >= 0 &&
              esp_http_client_get_status_code(c) == 200;
    if (ok && esp_http_client_read(c, out, (int)size - 1) <= 0) {
        out[0] = '\0';
    }
    end(h);
    return ok;
}

int board_http_put(board_http_t *h, const void *body, size_t len, char *reply, size_t size)
{
    esp_http_client_handle_t c = client(h);
    /* The body in one write: within one send(), lwIP refills the TCP send buffer at every acknowledgement, while
     * before each write esp_transport waits on select(), which reports the socket writable only once half the buffer
     * is free. A send() cut by the socket timeout returns what it queued, and esp_http_client_write carries on. */
    int status;
    if (esp_http_client_open(c, (int)len) != ESP_OK) {
        status = BOARD_HTTP_NOT_REACHED;
    } else if (esp_http_client_write(c, body, (int)len) != (int)len) {
        status = BOARD_HTTP_BODY_CUT;
    } else if (esp_http_client_fetch_headers(c) < 0) {
        status = BOARD_HTTP_NO_ANSWER;
    } else {
        status = esp_http_client_get_status_code(c);
        esp_http_client_read(c, reply, (int)size - 1);
    }
    end(h);
    return status;
}

int board_http_post(board_http_t *h, const char *content_type, const char *body, size_t len, char *reply, size_t size)
{
    esp_http_client_handle_t c = client(h);
    esp_http_client_set_header(c, "Content-Type", content_type);
    int status = BOARD_HTTP_NOT_REACHED;
    reply[0] = '\0';
    if (esp_http_client_open(c, (int)len) == ESP_OK && esp_http_client_write(c, body, (int)len) == (int)len &&
        esp_http_client_fetch_headers(c) >= 0) {
        status = esp_http_client_get_status_code(c);
        int got = esp_http_client_read(c, reply, (int)size - 1);
        reply[got > 0 ? got : 0] = '\0';
    }
    end(h);
    return status;
}

int64_t board_http_stream(board_http_t *h)
{
    esp_http_client_handle_t c = client(h);
    return esp_http_client_open(c, 0) == ESP_OK ? esp_http_client_fetch_headers(c) : -1;
}

int board_http_status(board_http_t *h)
{
    return esp_http_client_get_status_code(client(h));
}

int board_http_read(board_http_t *h, void *buf, size_t size)
{
    return esp_http_client_read(client(h), buf, (int)size);
}

void board_http_end(board_http_t *h)
{
    end(h);
}
