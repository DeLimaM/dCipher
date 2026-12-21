/*
 * The board's network on the host: Wi-Fi networks that come and go with virtual time, the default event loop, the
 * Tailscale tunnel (MicroLink) and the HTTP client. The HTTP client speaks real HTTP over loopback to the NAS code the
 * test runs; it only reaches it while the board has joined a network and the tunnel is up, as the real one only
 * reaches the NAS's tailnet address through the tunnel.
 *
 * Network operations take virtual time (association, scan, round trips, bodies at the link's rate): the recorder runs
 * meanwhile, and a capture can start in the middle of an upload. The NAS answers in no virtual time.
 */
#include <arpa/inet.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <openssl/evp.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <unistd.h>
#include <zlib.h>

#include "freertos/FreeRTOS.h"
#include "microlink.h"
#include "miniz.h"
#include "sim_hw.h"
#include "sim_idf.h"
#include "sim_kernel.h"

#define MAX_NETWORKS 8
#define MAX_DOWN 8
#define MAX_EVENTS 8
#define MAX_HANDLERS 8
#define MAX_HEADERS 8
#define SCAN_MS 2000u           /* active scan of every channel */
#define JOIN_MS 1500u           /* association, then an address from DHCP */
#define JOIN_FAIL_MS 3000u      /* no answer from the access point, or wrong password */
#define TUNNEL_MS 3000u         /* registration with the Tailscale server and the NAS's peer */
#define ROUND_TRIP_MS 100u      /* through the relay */
#define SOCKET_TIMEOUT_S 60     /* the local NAS answers in far less: past this, the test is broken */
#define RESPONSE_MAX (64u * 1024u)

esp_event_base_t const WIFI_EVENT = "WIFI_EVENT";
esp_event_base_t const IP_EVENT = "IP_EVENT";
uint16_t ml_derp_region;

static sim_net_stats_t g_stats;
static uint32_t g_wifi_stops;

static uint64_t now_ms(void)
{
    return sim_now_us() / 1000u;
}

/* Blocks the calling task for `ms` of virtual time, as a driver waiting on the radio would. */
static void wait_ms(uint32_t ms)
{
    if (ms > 0) {
        vTaskDelay(pdMS_TO_TICKS(ms));
    }
}

/* ------------------------------------------------------------------------------------- the scenario ---- */

typedef struct {
    char ssid[33], pass[65];
    int8_t rssi;
    uint64_t from_ms, to_ms;
} network_t;

static network_t g_nets[MAX_NETWORKS];
static size_t g_nnets;
static struct {
    uint64_t from_ms, to_ms;
} g_down[MAX_DOWN];
static size_t g_ndown;
static struct {
    uint64_t from_ms, to_ms;
} g_scan_fail[MAX_DOWN];
static size_t g_nscan_fail;
static uint32_t g_cut_nth, g_cut_bytes;
static uint32_t g_rate = 100000u;
static int g_clock_fd = -1;

void sim_wifi_add(const char *ssid, const char *pass, int8_t rssi, uint64_t from_ms, uint64_t to_ms)
{
    if (g_nnets == MAX_NETWORKS || strlen(ssid) > 32 || strlen(pass) > 64) {
        sim_fail("network %s refused", ssid);
    }
    network_t *n = &g_nets[g_nnets++];
    snprintf(n->ssid, sizeof(n->ssid), "%s", ssid);
    snprintf(n->pass, sizeof(n->pass), "%s", pass);
    n->rssi = rssi;
    n->from_ms = from_ms;
    n->to_ms = to_ms;
}

void sim_nas_down(uint64_t from_ms, uint64_t to_ms)
{
    if (g_ndown == MAX_DOWN) {
        sim_fail("too many NAS outages");
    }
    g_down[g_ndown].from_ms = from_ms;
    g_down[g_ndown].to_ms = to_ms;
    g_ndown++;
}

void sim_scan_fail(uint64_t from_ms, uint64_t to_ms)
{
    if (g_nscan_fail == MAX_DOWN) {
        sim_fail("too many scan failures");
    }
    g_scan_fail[g_nscan_fail].from_ms = from_ms;
    g_scan_fail[g_nscan_fail].to_ms = to_ms;
    g_nscan_fail++;
}

static bool scan_fails(uint64_t t)
{
    for (size_t i = 0; i < g_nscan_fail; i++) {
        if (t >= g_scan_fail[i].from_ms && t < g_scan_fail[i].to_ms) {
            return true;
        }
    }
    return false;
}

static bool g_no_deflate; /* the NAS predates compressed archive uploads: its health reply does not offer them */

void sim_http_no_deflate(void)
{
    g_no_deflate = true;
}

static bool g_deflate_spoilt; /* every compressed archive chunk reaches the NAS damaged */

void sim_http_spoil_deflate(void)
{
    g_deflate_spoilt = true;
}

void sim_http_cut(uint32_t nth, uint32_t bytes)
{
    g_cut_nth = nth;
    g_cut_bytes = bytes;
}

void sim_nas_clock(const char *path)
{
    g_clock_fd = open(path, O_RDWR | O_CREAT | O_TRUNC, 0644);
    if (g_clock_fd < 0) {
        sim_fail("cannot open %s", path);
    }
}

/* World time, for the NAS's clock to follow: 8 bytes, little-endian, ms. */
static void publish_clock(void)
{
    uint64_t t = now_ms();
    uint8_t le[8];
    for (int i = 0; i < 8; i++) {
        le[i] = (uint8_t)(t >> (8 * i));
    }
    if (g_clock_fd >= 0 && pwrite(g_clock_fd, le, sizeof(le), 0) != (ssize_t)sizeof(le)) {
        sim_fail("cannot write the NAS clock");
    }
}

void sim_link_rate(uint32_t bytes_per_s)
{
    g_rate = bytes_per_s > 0 ? bytes_per_s : 1u;
}

sim_net_stats_t sim_net_stats(void)
{
    return g_stats;
}

uint32_t sim_wifi_stops(void)
{
    return g_wifi_stops;
}

static bool visible(const network_t *n, uint64_t t)
{
    return t >= n->from_ms && t < n->to_ms;
}

static bool nas_down(uint64_t t)
{
    for (size_t i = 0; i < g_ndown; i++) {
        if (t >= g_down[i].from_ms && t < g_down[i].to_ms) {
            return true;
        }
    }
    return false;
}

/* ------------------------------------------------------------------------------- default event loop ---- */

typedef struct {
    esp_event_base_t base;
    int32_t id;
} event_t;

static struct {
    esp_event_base_t base;
    int32_t id;
    esp_event_handler_t fn;
    void *arg;
} g_handlers[MAX_HANDLERS];
static size_t g_nhandlers;
static QueueHandle_t g_loop;

/* Events raised by the radio, due at a virtual time: handed to the loop by an interrupt. */
static struct {
    uint64_t due_us;
    event_t ev;
} g_due[MAX_EVENTS];
static size_t g_ndue;

static void raise_at(uint64_t due_ms, esp_event_base_t base, int32_t id)
{
    if (g_ndue == MAX_EVENTS) {
        sim_fail("too many Wi-Fi events pending");
    }
    g_due[g_ndue].due_us = due_ms * 1000u;
    g_due[g_ndue].ev = (event_t){.base = base, .id = id};
    g_ndue++;
}

static uint64_t events_next_us(void *ctx)
{
    (void)ctx;
    uint64_t next = UINT64_MAX;
    for (size_t i = 0; i < g_ndue; i++) {
        next = g_due[i].due_us < next ? g_due[i].due_us : next;
    }
    return next;
}

static void events_fire(void *ctx, uint64_t now_us)
{
    (void)ctx;
    size_t kept = 0;
    for (size_t i = 0; i < g_ndue; i++) {
        if (g_due[i].due_us <= now_us) {
            if (xQueueSendFromISR(g_loop, &g_due[i].ev, NULL) != pdTRUE) {
                sim_fail("event loop queue full");
            }
        } else {
            g_due[kept++] = g_due[i];
        }
    }
    g_ndue = kept;
}

static void got_ip(void);

static void loop_task(void *arg)
{
    (void)arg;
    event_t ev;
    for (;;) {
        xQueueReceive(g_loop, &ev, portMAX_DELAY);
        if (ev.base == IP_EVENT && ev.id == IP_EVENT_STA_GOT_IP) {
            got_ip(); /* the driver's own state first, as the Wi-Fi stack does before the handlers */
        }
        for (size_t i = 0; i < g_nhandlers; i++) {
            if (g_handlers[i].base == ev.base && (g_handlers[i].id == ev.id || g_handlers[i].id == ESP_EVENT_ANY_ID)) {
                g_handlers[i].fn(g_handlers[i].arg, ev.base, ev.id, NULL);
            }
        }
    }
}

esp_err_t esp_event_loop_create_default(void)
{
    if (g_loop != NULL) {
        return ESP_ERR_INVALID_STATE;
    }
    g_loop = xQueueCreate(16, sizeof(event_t));
    sim_kernel_add_irq(&(sim_irq_t){.next_us = events_next_us, .fire = events_fire});
    xTaskCreatePinnedToCore(loop_task, "sys_evt", 4096, NULL, 20, NULL, 0);
    return ESP_OK;
}

esp_err_t esp_event_handler_register(esp_event_base_t base, int32_t id, esp_event_handler_t handler, void *arg)
{
    if (g_nhandlers == MAX_HANDLERS) {
        return ESP_ERR_NO_MEM;
    }
    g_handlers[g_nhandlers].base = base;
    g_handlers[g_nhandlers].id = id;
    g_handlers[g_nhandlers].fn = handler;
    g_handlers[g_nhandlers].arg = arg;
    g_nhandlers++;
    return ESP_OK;
}

esp_err_t esp_netif_init(void)
{
    return ESP_OK;
}

esp_netif_t *esp_netif_create_default_wifi_sta(void)
{
    static int netif;
    return (esp_netif_t *)&netif;
}

/* ---------------------------------------------------------------------------------------------- Wi-Fi ---- */

static bool g_started;
static wifi_config_t g_config;
static const network_t *g_joining; /* association in progress */
static const network_t *g_joined;  /* address obtained */
static wifi_ap_record_t g_scan[MAX_NETWORKS];
static uint16_t g_nscan;

/* A joined network that stopped being visible: the link drops, as the access point's beacons stop. */
static void link_drops_due(uint64_t now)
{
    if (g_joined != NULL && !visible(g_joined, now)) {
        g_joined = NULL;
        g_stats.drops++;
        raise_at(now, WIFI_EVENT, WIFI_EVENT_STA_DISCONNECTED);
    }
}

/* The next time a joined network stops being visible: an interrupt then, so that the drop happens on time. */
static uint64_t drops_next_us(void *ctx)
{
    (void)ctx;
    return g_joined != NULL && g_joined->to_ms != UINT64_MAX ? g_joined->to_ms * 1000u : UINT64_MAX;
}

static void drops_fire(void *ctx, uint64_t now_us)
{
    (void)ctx;
    link_drops_due(now_us / 1000u);
}

esp_err_t esp_wifi_init(const wifi_init_config_t *config)
{
    (void)config;
    if (g_loop == NULL) {
        return ESP_ERR_INVALID_STATE; /* the default event loop comes first */
    }
    sim_kernel_add_irq(&(sim_irq_t){.next_us = drops_next_us, .fire = drops_fire});
    return ESP_OK;
}

esp_err_t esp_wifi_set_storage(wifi_storage_t storage)
{
    (void)storage;
    return ESP_OK;
}

static wifi_ps_type_t g_wifi_ps = WIFI_PS_MIN_MODEM; /* ESP-IDF's default */

esp_err_t esp_wifi_set_ps(wifi_ps_type_t type)
{
    g_wifi_ps = type;
    return ESP_OK;
}

esp_err_t esp_wifi_set_mode(wifi_mode_t mode)
{
    return mode == WIFI_MODE_STA ? ESP_OK : ESP_ERR_INVALID_ARG;
}

esp_err_t esp_wifi_start(void)
{
    g_started = true;
    return ESP_OK;
}

esp_err_t esp_wifi_stop(void)
{
    g_wifi_stops++;
    g_started = false;
    g_joined = NULL;
    g_joining = NULL;
    return ESP_OK;
}

esp_err_t esp_wifi_set_config(wifi_interface_t interface, wifi_config_t *conf)
{
    if (interface != WIFI_IF_STA) {
        return ESP_ERR_INVALID_ARG;
    }
    g_config = *conf;
    return ESP_OK;
}

/* Field of wifi_config_t, which need not end with a zero. */
static void field(char *out, size_t size, const uint8_t *in, size_t in_size)
{
    size_t n = strnlen((const char *)in, in_size);
    n = n < size - 1 ? n : size - 1;
    memcpy(out, in, n);
    out[n] = '\0';
}

esp_err_t esp_wifi_connect(void)
{
    if (!g_started) {
        return ESP_ERR_INVALID_STATE;
    }
    char ssid[33], pass[65];
    field(ssid, sizeof(ssid), g_config.sta.ssid, sizeof(g_config.sta.ssid));
    field(pass, sizeof(pass), g_config.sta.password, sizeof(g_config.sta.password));
    uint64_t t = now_ms();
    g_joining = NULL;
    for (size_t i = 0; i < g_nnets; i++) {
        if (strcmp(g_nets[i].ssid, ssid) == 0 && strcmp(g_nets[i].pass, pass) == 0 && visible(&g_nets[i], t + JOIN_MS)) {
            g_joining = &g_nets[i];
        }
    }
    if (g_joining != NULL) {
        raise_at(t + JOIN_MS, IP_EVENT, IP_EVENT_STA_GOT_IP);
    } else {
        g_stats.join_failures++;
        raise_at(t + JOIN_FAIL_MS, WIFI_EVENT, WIFI_EVENT_STA_DISCONNECTED);
    }
    return ESP_OK;
}

esp_err_t esp_wifi_disconnect(void)
{
    g_joined = NULL;
    g_joining = NULL;
    return ESP_OK;
}

/* The board has an address on a network that is still there. */
static bool joined(void)
{
    return g_started && g_joined != NULL && visible(g_joined, now_ms());
}

/* The address event: the association that was in progress is done, if the network is still there. */
static void got_ip(void)
{
    if (g_joining != NULL && visible(g_joining, now_ms())) {
        g_joined = g_joining;
        g_stats.joins++;
    }
    g_joining = NULL;
}

esp_err_t esp_wifi_scan_start(const wifi_scan_config_t *config, bool block)
{
    if (!g_started || !block) {
        return ESP_ERR_INVALID_STATE;
    }
    if (g_stats.scans++ == 0) {
        g_stats.first_scan_ms = sim_now_us() / 1000u;
    }
    g_nscan = 0;
    if (scan_fails(now_ms())) {
        g_stats.scan_failures++;
        return ESP_FAIL;
    }
    wait_ms(SCAN_MS);
    uint64_t t = now_ms();
    for (size_t i = 0; i < g_nnets; i++) {
        bool named = config->ssid == NULL || strcmp((const char *)config->ssid, g_nets[i].ssid) == 0;
        if (named && visible(&g_nets[i], t)) {
            wifi_ap_record_t *r = &g_scan[g_nscan++];
            memset(r, 0, sizeof(*r));
            memcpy(r->ssid, g_nets[i].ssid, strlen(g_nets[i].ssid));
            r->rssi = g_nets[i].rssi;
        }
    }
    return ESP_OK;
}

esp_err_t esp_wifi_scan_get_ap_num(uint16_t *number)
{
    *number = g_nscan;
    return ESP_OK;
}

esp_err_t esp_wifi_scan_get_ap_records(uint16_t *number, wifi_ap_record_t *ap_records)
{
    uint16_t n = *number < g_nscan ? *number : g_nscan;
    memcpy(ap_records, g_scan, n * sizeof(*ap_records));
    *number = n;
    g_nscan = 0;
    return ESP_OK;
}

esp_err_t esp_wifi_clear_ap_list(void)
{
    g_nscan = 0;
    return ESP_OK;
}

esp_err_t esp_wifi_sta_get_rssi(int *rssi)
{
    if (!joined()) {
        return ESP_FAIL;
    }
    *rssi = g_joined->rssi;
    return ESP_OK;
}

/* -------------------------------------------------------------------------------------- MicroLink ---- */

struct microlink_s {
    microlink_config_t cfg;
    bool started;
    uint64_t up_at_ms; /* registration done, if the Wi-Fi held */
};

struct microlink_tcp_socket {
    int unused;
};

static microlink_t *g_ml;

microlink_t *microlink_init(const microlink_config_t *config)
{
    if (g_ml != NULL) {
        sim_fail("microlink_init while an instance is alive");
    }
    g_ml = calloc(1, sizeof(*g_ml));
    if (g_ml == NULL) {
        return NULL;
    }
    g_ml->cfg = *config;
    return g_ml;
}

esp_err_t microlink_start(microlink_t *ml)
{
    ml->started = true;
    ml->up_at_ms = now_ms() + TUNNEL_MS;
    g_stats.tunnels++;
    return ESP_OK;
}

esp_err_t microlink_stop(microlink_t *ml)
{
    ml->started = false;
    return ESP_OK;
}

void microlink_destroy(microlink_t *ml)
{
    if (ml != g_ml) {
        sim_fail("microlink_destroy of an unknown instance");
    }
    free(ml);
    g_ml = NULL;
}

bool microlink_is_connected(const microlink_t *ml)
{
    return ml != NULL && ml->started && joined() && now_ms() >= ml->up_at_ms;
}

microlink_state_t microlink_get_state(const microlink_t *ml)
{
    return microlink_is_connected(ml) ? ML_STATE_CONNECTED : ML_STATE_REGISTERING;
}

/* One peer, the NAS, on the board's own relay: known once registered. */
int microlink_get_peer_count(const microlink_t *ml)
{
    return microlink_is_connected(ml) ? 1 : 0;
}

esp_err_t microlink_get_peer_info(const microlink_t *ml, int index, microlink_peer_info_t *info)
{
    if (index != 0 || microlink_get_peer_count(ml) == 0) {
        return ESP_ERR_INVALID_ARG;
    }
    memset(info, 0, sizeof(*info));
    info->vpn_ip = ml->cfg.priority_peer_ip;
    snprintf(info->hostname, sizeof(info->hostname), "nas");
    info->online = true;
    info->derp_region = ml_derp_region;
    return ESP_OK;
}

uint32_t microlink_parse_ip(const char *ip_str)
{
    struct in_addr a;
    return inet_pton(AF_INET, ip_str, &a) == 1 ? ntohl(a.s_addr) : 0;
}

/* The tunnel up and the NAS listening. */
static bool nas_reachable(void)
{
    return microlink_is_connected(g_ml) && !nas_down(now_ms());
}

microlink_tcp_socket_t *microlink_tcp_connect(microlink_t *ml, uint32_t dest_ip, uint16_t dest_port,
                                              uint32_t timeout_ms)
{
    (void)ml;
    (void)dest_ip;
    (void)dest_port;
    (void)timeout_ms;
    wait_ms(ROUND_TRIP_MS);
    static microlink_tcp_socket_t sock;
    return nas_reachable() ? &sock : NULL;
}

void microlink_tcp_close(microlink_tcp_socket_t *sock)
{
    (void)sock;
}

/* ------------------------------------------------------------------------------------- HTTP client ---- */

struct esp_http_client {
    char host[64], target[256];
    uint16_t port;
    esp_http_client_method_t method;
    char headers[MAX_HEADERS][160];
    size_t nheaders;
    int fd;
    bool archive;  /* PUT /api/archive */
    uint32_t nth;  /* its rank among the archive uploads */
    uint32_t count; /* the sectors it carries (`count`) */
    int announced, to_write; /* body bytes announced, and not yet written */
    int status;
    char *body;
    size_t body_len, body_pos;
};

static const char *const METHODS[] = {"GET", "POST", "PUT"};

esp_http_client_handle_t esp_http_client_init(const esp_http_client_config_t *config)
{
    struct esp_http_client *c = calloc(1, sizeof(*c));
    if (c == NULL) {
        return NULL;
    }
    unsigned port;
    int consumed = 0;
    if (sscanf(config->url, "http://%63[^:/]:%u%n", c->host, &port, &consumed) != 2 || port == 0 || port > 65535u) {
        sim_fail("URL %s: only http://host:port/path", config->url);
    }
    c->port = (uint16_t)port;
    snprintf(c->target, sizeof(c->target), "%s", config->url[consumed] != '\0' ? config->url + consumed : "/");
    c->method = config->method;
    c->fd = -1;
    c->status = -1;
    return c;
}

esp_err_t esp_http_client_set_header(esp_http_client_handle_t c, const char *key, const char *value)
{
    if (c->nheaders == MAX_HEADERS) {
        return ESP_ERR_NO_MEM;
    }
    snprintf(c->headers[c->nheaders++], sizeof(c->headers[0]), "%s: %s", key, value);
    return ESP_OK;
}

esp_err_t esp_http_client_set_timeout_ms(esp_http_client_handle_t c, int timeout_ms)
{
    (void)c;
    (void)timeout_ms;
    return ESP_OK;
}

static void count_route(const struct esp_http_client *c)
{
    const char *t = c->target;
    uint32_t *n = strncmp(t, "/api/health", 11) == 0    ? &g_stats.health
                  : strncmp(t, "/api/archive", 12) == 0 ? &g_stats.archive
                  : strncmp(t, "/api/poll", 9) == 0     ? &g_stats.poll
                  : strncmp(t, "/api/config", 11) == 0  ? &g_stats.config
                  : strncmp(t, "/api/device", 11) == 0  ? &g_stats.device
                                                        : &g_stats.other;
    (*n)++;
}

static void send_all(int fd, const void *buf, size_t len)
{
    const char *p = buf;
    while (len > 0) {
        ssize_t n = send(fd, p, len, MSG_NOSIGNAL);
        if (n <= 0) {
            sim_fail("local NAS: send failed");
        }
        p += n;
        len -= (size_t)n;
    }
}

static void drop_socket(struct esp_http_client *c)
{
    if (c->fd >= 0) {
        close(c->fd);
        c->fd = -1;
    }
}

esp_err_t esp_http_client_open(esp_http_client_handle_t c, int write_len)
{
    if (g_stats.requests++ == 0) {
        g_stats.first_request_ms = sim_now_us() / 1000u;
    }
    wait_ms(ROUND_TRIP_MS);
    if (!nas_reachable()) {
        g_stats.refused++;
        return ESP_FAIL;
    }
    count_route(c);
    if (g_wifi_ps != WIFI_PS_NONE) {
        sim_fail("request to the NAS with Wi-Fi power save on: replies wait for the next beacon");
    }
    /* Once per request, before it reaches the NAS: the NAS reads its clock when the request starts, at a moment of
     * real time the simulation does not control. */
    publish_clock();
    c->archive = strncmp(c->target, "/api/archive", 12) == 0 && c->method == HTTP_METHOD_PUT;
    c->nth = c->archive ? g_stats.archive : 0;
    const char *count = c->archive ? strstr(c->target, "&count=") : NULL;
    c->count = count != NULL ? (uint32_t)strtoul(count + 7, NULL, 10) : 0;
    c->fd = socket(AF_INET, SOCK_STREAM, 0);
    struct sockaddr_in addr = {.sin_family = AF_INET, .sin_port = htons(c->port)};
    struct timeval tv = {.tv_sec = SOCKET_TIMEOUT_S};
    if (c->fd < 0 || inet_pton(AF_INET, c->host, &addr.sin_addr) != 1 ||
        setsockopt(c->fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv)) != 0 ||
        connect(c->fd, (struct sockaddr *)&addr, sizeof(addr)) != 0) {
        sim_fail("local NAS %s:%u not listening", c->host, c->port);
    }
    char head[2048];
    int n = snprintf(head, sizeof(head), "%s %s HTTP/1.1\r\nHost: %s:%u\r\nConnection: close\r\n", METHODS[c->method],
                     c->target, c->host, c->port);
    for (size_t i = 0; i < c->nheaders; i++) {
        n += snprintf(head + n, sizeof(head) - (size_t)n, "%s\r\n", c->headers[i]);
    }
    if (write_len > 0 || c->method != HTTP_METHOD_GET) {
        n += snprintf(head + n, sizeof(head) - (size_t)n, "Content-Length: %d\r\n", write_len);
    }
    n += snprintf(head + n, sizeof(head) - (size_t)n, "\r\n");
    send_all(c->fd, head, (size_t)n);
    c->announced = write_len;
    c->to_write = write_len;
    return ESP_OK;
}

int esp_http_client_write(esp_http_client_handle_t c, const char *buffer, int len)
{
    if (c->fd < 0 || len > c->to_write) {
        return -1;
    }
    int n = len;
    bool cut = c->archive && c->nth == g_cut_nth && (uint32_t)len > g_cut_bytes;
    if (cut) {
        n = (int)g_cut_bytes;
    }
    wait_ms((uint32_t)((uint64_t)n * 1000u / g_rate));
    if (!nas_reachable()) { /* link or NAS lost while the body went out */
        drop_socket(c);
        return -1;
    }
    if (g_deflate_spoilt && c->archive && strstr(c->target, "&enc=deflate") != NULL && n > 2) {
        char *spoilt = malloc((size_t)n);
        if (spoilt == NULL) {
            sim_fail("out of memory");
        }
        memcpy(spoilt, buffer, (size_t)n);
        spoilt[2] = (char)(spoilt[2] ^ 0xFF); /* the first deflate block's header: the NAS cannot inflate it */
        send_all(c->fd, spoilt, (size_t)n);
        free(spoilt);
    } else {
        send_all(c->fd, buffer, (size_t)n);
    }
    c->to_write -= n;
    if (cut) {
        g_stats.cut++;
        drop_socket(c);
    }
    return n;
}

/* The whole answer (the NAS closes the connection after it), headers parsed. False if the connection broke. */
static bool receive(struct esp_http_client *c)
{
    static char buf[RESPONSE_MAX + 1];
    size_t len = 0;
    ssize_t n;
    while (len < RESPONSE_MAX && (n = recv(c->fd, buf + len, RESPONSE_MAX - len, 0)) > 0) {
        len += (size_t)n;
    }
    buf[len] = '\0';
    char *end = strstr(buf, "\r\n\r\n");
    int status;
    if (end == NULL || sscanf(buf, "HTTP/1.%*d %d", &status) != 1) {
        return false;
    }
    c->status = status;
    c->body_len = len - (size_t)(end + 4 - buf);
    c->body = malloc(c->body_len + 1);
    if (c->body == NULL) {
        sim_fail("out of memory");
    }
    memcpy(c->body, end + 4, c->body_len);
    c->body[c->body_len] = '\0';
    bool health = strncmp(c->target, "/api/health", 11) == 0;
    char *offer = g_no_deflate && health ? strstr(c->body, "\"archive_deflate\"") : NULL;
    if (offer != NULL) {
        memcpy(offer, "\"archive_unknown\"", 17); /* same length: Content-Length still holds */
    }
    c->body_pos = 0;
    return true;
}

int64_t esp_http_client_fetch_headers(esp_http_client_handle_t c)
{
    if (c->fd < 0 || c->to_write != 0) {
        return -1; /* the request never went out whole */
    }
    wait_ms(ROUND_TRIP_MS);
    if (!nas_reachable()) {
        drop_socket(c);
        return -1;
    }
    if (!receive(c)) {
        drop_socket(c);
        return -1;
    }
    if (c->archive && c->status == 200) {
        g_stats.archive_bytes += (uint32_t)c->announced;
        g_stats.archive_sectors += c->count;
    }
    return (int64_t)c->body_len;
}

int esp_http_client_get_status_code(esp_http_client_handle_t c)
{
    return c->status;
}

int esp_http_client_read(esp_http_client_handle_t c, char *buffer, int len)
{
    if (c->body == NULL) {
        return -1;
    }
    size_t n = c->body_len - c->body_pos;
    n = n < (size_t)len ? n : (size_t)len;
    memcpy(buffer, c->body + c->body_pos, n);
    c->body_pos += n;
    return (int)n;
}

esp_err_t esp_http_client_close(esp_http_client_handle_t c)
{
    drop_socket(c);
    return ESP_OK;
}

esp_err_t esp_http_client_cleanup(esp_http_client_handle_t c)
{
    drop_socket(c);
    free(c->body);
    free(c);
    return ESP_OK;
}

/* ------------------------------------------------------------------------------------ compression ---- */

/* The ROM's tdefl as the board calls it, into a buffer: a zlib stream (the header asked by the flags), fed a piece at a
 * time, DONE once TDEFL_FINISH has flushed everything. The level follows the probes, as miniz maps them. */
tdefl_status tdefl_init(tdefl_compressor *d, tdefl_put_buf_func_ptr pPut_buf_func, void *pPut_buf_user, int flags)
{
    (void)pPut_buf_user;
    if (pPut_buf_func != NULL || !(flags & TDEFL_WRITE_ZLIB_HEADER)) {
        sim_fail("tdefl: only a zlib stream into a buffer");
    }
    if (d->open) {
        deflateEnd(&d->zs);
    }
    int probes = flags & TDEFL_MAX_PROBES_MASK;
    memset(&d->zs, 0, sizeof(d->zs));
    d->open = deflateInit(&d->zs, probes <= 1 ? 1 : probes <= 6 ? 2 : probes <= 32 ? 3 : 6) == Z_OK;
    d->flags = flags;
    return d->open ? TDEFL_STATUS_OKAY : TDEFL_STATUS_BAD_PARAM;
}

tdefl_status tdefl_compress(tdefl_compressor *d, const void *pIn_buf, size_t *pIn_buf_size, void *pOut_buf,
                            size_t *pOut_buf_size, tdefl_flush flush)
{
    if (!d->open) {
        return TDEFL_STATUS_BAD_PARAM;
    }
    d->zs.next_in = (Bytef *)(uintptr_t)pIn_buf;
    d->zs.avail_in = (uInt)*pIn_buf_size;
    d->zs.next_out = pOut_buf;
    d->zs.avail_out = (uInt)*pOut_buf_size;
    int z = deflate(&d->zs, flush == TDEFL_FINISH ? Z_FINISH : Z_NO_FLUSH);
    *pIn_buf_size -= d->zs.avail_in;
    *pOut_buf_size -= d->zs.avail_out;
    if (z == Z_STREAM_END) {
        deflateEnd(&d->zs);
        d->open = false;
        return TDEFL_STATUS_DONE;
    }
    return z == Z_OK || z == Z_BUF_ERROR ? TDEFL_STATUS_OKAY : TDEFL_STATUS_BAD_PARAM;
}

/* ---------------------------------------------------------------------------------------- hashing ---- */

psa_status_t psa_hash_compute(psa_algorithm_t alg, const uint8_t *input, size_t input_length, uint8_t *hash,
                              size_t hash_size, size_t *hash_length)
{
    unsigned int n = 0;
    if (alg != PSA_ALG_SHA_256 || hash_size < 32 || EVP_Digest(input, input_length, hash, &n, EVP_sha256(), NULL) != 1) {
        return -1;
    }
    *hash_length = n;
    return PSA_SUCCESS;
}

/* Hash computed piece by piece: the image of an update, as it arrives. */
psa_status_t psa_hash_setup(psa_hash_operation_t *operation, psa_algorithm_t alg)
{
    if (alg != PSA_ALG_SHA_256 || operation->ctx != NULL) {
        return -1;
    }
    EVP_MD_CTX *ctx = EVP_MD_CTX_new();
    if (ctx == NULL || EVP_DigestInit_ex(ctx, EVP_sha256(), NULL) != 1) {
        EVP_MD_CTX_free(ctx);
        return -1;
    }
    operation->ctx = ctx;
    return PSA_SUCCESS;
}

psa_status_t psa_hash_update(psa_hash_operation_t *operation, const uint8_t *input, size_t input_length)
{
    return operation->ctx != NULL && EVP_DigestUpdate(operation->ctx, input, input_length) == 1 ? PSA_SUCCESS : -1;
}

psa_status_t psa_hash_finish(psa_hash_operation_t *operation, uint8_t *hash, size_t hash_size, size_t *hash_length)
{
    unsigned int n = 0;
    bool ok = operation->ctx != NULL && hash_size >= 32 && EVP_DigestFinal_ex(operation->ctx, hash, &n) == 1;
    psa_hash_abort(operation);
    *hash_length = n;
    return ok ? PSA_SUCCESS : -1;
}

psa_status_t psa_hash_abort(psa_hash_operation_t *operation)
{
    EVP_MD_CTX_free(operation->ctx);
    operation->ctx = NULL;
    return PSA_SUCCESS;
}
