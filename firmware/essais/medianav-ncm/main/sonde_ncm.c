/* Sonde NCM : la carte se présente comme une carte réseau USB (CDC-NCM) et note ce que l'hôte en fait.
 *
 * Question (medianav/etude.md) : le pilote jcdc_ncm de la pile USB Jungo du MediaNav configure-t-il une carte réseau
 * USB, demande-t-il une adresse, répond-il en IP ? Rien n'est modifié sur le MediaNav : la sonde répond (DHCP, ARP,
 * ping) et tente quelques connexions TCP une fois l'adresse donnée. Aucun bus de la voiture n'est touché.
 *
 * Une mise sous tension = une session, gardée en NVS (les 8 dernières). Lecture : brancher la carte sur un PC, qui
 * reçoit une adresse du même serveur DHCP, puis http://192.168.77.1/ ; /clear vide le journal.
 *
 * LED verte (GPIO17, 0 = allumée) : éteinte = aucun hôte ; lente (1 Hz) = configurée par l'hôte ; rapide (5 Hz) =
 * trames reçues ; fixe = adresse attribuée ; fixe avec une coupure brève toutes les 2 s = l'hôte répond au ping.
 */
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <stdio.h>
#include <string.h>

#include "dhcpserver/dhcpserver.h"
#include "driver/gpio.h"
#include "esp_check.h"
#include "esp_event.h"
#include "esp_http_server.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "lwip/esp_netif_net_stack.h"
#include "lwip/sockets.h"
#include "nvs.h"
#include "nvs_flash.h"
#include "ping/ping_sock.h"
#include "tinyusb.h"
#include "tinyusb_default_config.h"
#include "tinyusb_net.h"
#include "trames.h"

static const char *TAG = "sonde";

#define LED_GPIO GPIO_NUM_17      /* LED verte « RS485 », cathode sur la broche : 0 l'allume */
#define RS485_EN_GPIO GPIO_NUM_21 /* reste à 0 : le transceiver RS485 n'émet jamais */
#define CAN_TX_GPIO GPIO_NUM_15   /* TWAI non utilisé : broche tenue au niveau récessif */

#define MAX_SESSIONS 8
#define SAVE_PERIOD_MS 5000
#define PROBE_DELAY_MS 2000
#define PROBE_TIMEOUT_S 2

/* FTP, Telnet, HTTP, RAPI, synchronisation ActiveSync : ce qu'une unité Windows CE pourrait écouter. */
static const uint16_t PROBE_PORTS[TRAMES_N_PROBE] = {21, 23, 80, 990, 5678, 5679};

static session_t s_cur;
static SemaphoreHandle_t s_lock;
static bool s_dirty;
static esp_netif_t *s_netif;
static TaskHandle_t s_probe_task;

/* État de la connexion en cours, pour la LED : remis à zéro au débranchement. */
static volatile bool s_mounted, s_link_rx, s_link_lease, s_link_ping;

static uint32_t stamp(void)
{
    uint32_t ms = (uint32_t)(esp_timer_get_time() / 1000);
    return ms ? ms : 1;
}

static void lock(void)
{
    xSemaphoreTake(s_lock, portMAX_DELAY);
}

static void unlock(void)
{
    s_dirty = true;
    xSemaphoreGive(s_lock);
}

/* ------------------------------------------------------------------ journal ---- */

static void session_key(uint32_t boot, char key[8])
{
    snprintf(key, 8, "s%" PRIu32, boot % MAX_SESSIONS);
}

static void save_session(void)
{
    session_t copy;
    lock();
    s_cur.last_ms = stamp();
    copy = s_cur;
    s_dirty = false;
    xSemaphoreGive(s_lock);
    nvs_handle_t nvs;
    if (nvs_open("sonde", NVS_READWRITE, &nvs) != ESP_OK) {
        return;
    }
    char key[8];
    session_key(copy.boot, key);
    nvs_set_blob(nvs, key, &copy, sizeof(copy));
    nvs_commit(nvs);
    nvs_close(nvs);
}

static uint32_t next_boot(void)
{
    nvs_handle_t nvs;
    uint32_t boot = 0;
    if (nvs_open("sonde", NVS_READWRITE, &nvs) == ESP_OK) {
        nvs_get_u32(nvs, "boot", &boot);
        boot++;
        nvs_set_u32(nvs, "boot", boot);
        nvs_commit(nvs);
        nvs_close(nvs);
    }
    return boot;
}

static bool load_session(uint32_t boot, session_t *out)
{
    nvs_handle_t nvs;
    if (nvs_open("sonde", NVS_READONLY, &nvs) != ESP_OK) {
        return false;
    }
    char key[8];
    session_key(boot, key);
    size_t size = sizeof(*out);
    bool ok = nvs_get_blob(nvs, key, out, &size) == ESP_OK && size == sizeof(*out) &&
              out->version == TRAMES_RECORD_VERSION && out->boot == boot;
    nvs_close(nvs);
    return ok;
}

static void clear_sessions(void)
{
    nvs_handle_t nvs;
    if (nvs_open("sonde", NVS_READWRITE, &nvs) != ESP_OK) {
        return;
    }
    char key[8];
    for (uint32_t i = 0; i < MAX_SESSIONS; i++) {
        snprintf(key, sizeof(key), "s%" PRIu32, i);
        nvs_erase_key(nvs, key);
    }
    nvs_commit(nvs);
    nvs_close(nvs);
}

static void note_frame(const uint8_t *f, uint16_t len)
{
    lock();
    trames_note(&s_cur, f, len, stamp());
    s_link_rx = true;
    unlock();
}

/* ------------------------------------------------------- USB et pile réseau ---- */

static esp_err_t netif_transmit(void *h, void *buffer, size_t len)
{
    if (tinyusb_net_send_sync(buffer, (uint16_t)len, NULL, pdMS_TO_TICKS(100)) != ESP_OK) {
        lock();
        s_cur.tx_fail++;
        unlock();
    }
    return ESP_OK;
}

static void l2_free(void *h, void *buffer)
{
    free(buffer);
}

static esp_err_t usb_recv(void *buffer, uint16_t len, void *ctx)
{
    note_frame(buffer, len);
    if (s_netif == NULL) {
        return ESP_OK;
    }
    void *copy = malloc(len);
    if (copy == NULL) {
        lock();
        s_cur.rx_nomem++;
        unlock();
        return ESP_ERR_NO_MEM;
    }
    memcpy(copy, buffer, len);
    return esp_netif_receive(s_netif, copy, len, NULL);
}

static void usb_net_init(void *ctx)
{
    lock();
    s_cur.n_netinit++;
    if (!s_cur.t_netinit) {
        s_cur.t_netinit = stamp();
    }
    unlock();
}

static void usb_event(tinyusb_event_t *event, void *arg)
{
    lock();
    switch (event->id) {
    case TINYUSB_EVENT_ATTACHED:
        s_cur.n_attach++;
        if (!s_cur.t_attach) {
            s_cur.t_attach = stamp();
        }
        s_mounted = true;
        break;
    case TINYUSB_EVENT_DETACHED:
        s_cur.n_detach++;
        s_mounted = s_link_rx = s_link_lease = s_link_ping = false;
        break;
    case TINYUSB_EVENT_SUSPENDED:
        s_cur.n_suspend++;
        break;
    case TINYUSB_EVENT_RESUMED:
        s_cur.n_resume++;
        break;
    default:
        break;
    }
    unlock();
}

static void on_lease(void *arg, esp_event_base_t base, int32_t id, void *data)
{
    const ip_event_assigned_ip_to_client_t *e = data;
    lock();
    s_cur.lease_ip = e->ip.addr;
    if (!s_cur.t_lease) {
        s_cur.t_lease = stamp();
    }
    if (e->hostname[0] && !s_cur.hostname[0]) {
        trames_copy_text(s_cur.hostname, sizeof(s_cur.hostname), (const uint8_t *)e->hostname,
                         (uint32_t)strlen(e->hostname));
    }
    s_link_lease = true;
    unlock();
    xTaskNotify(s_probe_task, e->ip.addr, eSetValueWithOverwrite);
}

static esp_err_t start_network(void)
{
    /* Deux adresses MAC distinctes : celle de la carte vue par l'hôte, celle de la pile lwIP derrière elle. */
    const tinyusb_net_config_t net_cfg = {
        .mac_addr = {0x02, 0xdc, 0x1f, 0x00, 0x00, 0x01},
        .on_recv_callback = usb_recv,
        .on_init_callback = usb_net_init,
    };
    const tinyusb_config_t usb_cfg = TINYUSB_DEFAULT_CONFIG(usb_event);
    ESP_RETURN_ON_ERROR(tinyusb_driver_install(&usb_cfg), TAG, "TinyUSB");
    ESP_RETURN_ON_ERROR(tinyusb_net_init(&net_cfg), TAG, "NCM");

    static const esp_netif_ip_info_t ip_info = {
        .ip = {.addr = ESP_IP4TOADDR(192, 168, 77, 1)},
        .gw = {.addr = ESP_IP4TOADDR(192, 168, 77, 1)},
        .netmask = {.addr = ESP_IP4TOADDR(255, 255, 255, 0)},
    };
    esp_netif_inherent_config_t base = {
        .flags = ESP_NETIF_DHCP_SERVER | ESP_NETIF_FLAG_AUTOUP,
        .ip_info = &ip_info,
        .if_key = "ncm",
        .if_desc = "usb ncm probe",
        .route_prio = 10,
    };
    esp_netif_driver_ifconfig_t driver = {
        .handle = (void *)1, /* NCM : instance unique, poignée non nulle exigée */
        .transmit = netif_transmit,
        .driver_free_rx_buffer = l2_free,
    };
    struct esp_netif_netstack_config stack = {.lwip = {.init_fn = ethernetif_init, .input_fn = ethernetif_input}};
    esp_netif_config_t cfg = {.base = &base, .driver = &driver, .stack = &stack};
    s_netif = esp_netif_new(&cfg);
    ESP_RETURN_ON_FALSE(s_netif, ESP_FAIL, TAG, "esp_netif");
    const uint8_t lwip_mac[6] = {0x02, 0xdc, 0x1f, 0x00, 0x00, 0x02};
    esp_netif_set_mac(s_netif, (uint8_t *)lwip_mac);

    /* Ni passerelle ni DNS proposés : un PC branché pour la lecture garde sa route par défaut. */
    dhcps_offer_t none = 0;
    esp_netif_dhcps_option(s_netif, ESP_NETIF_OP_SET, ESP_NETIF_ROUTER_SOLICITATION_ADDRESS, &none, sizeof(none));
    esp_netif_dhcps_option(s_netif, ESP_NETIF_OP_SET, ESP_NETIF_DOMAIN_NAME_SERVER, &none, sizeof(none));
    uint32_t lease_min = 120;
    esp_netif_dhcps_option(s_netif, ESP_NETIF_OP_SET, ESP_NETIF_IP_ADDRESS_LEASE_TIME, &lease_min, sizeof(lease_min));
    ESP_RETURN_ON_ERROR(esp_event_handler_register(IP_EVENT, IP_EVENT_ASSIGNED_IP_TO_CLIENT, on_lease, NULL), TAG,
                        "event");
    esp_netif_action_start(s_netif, 0, 0, 0);
    return ESP_OK;
}

/* ------------------------------------------------- sondage de l'hôte en IP ---- */

static SemaphoreHandle_t s_ping_done;

static void ping_success(esp_ping_handle_t hdl, void *args)
{
    uint32_t rtt = 0;
    esp_ping_get_profile(hdl, ESP_PING_PROF_TIMEGAP, &rtt, sizeof(rtt));
    lock();
    s_cur.ping_recv++;
    s_cur.ping_rtt_ms = (uint16_t)rtt;
    if (!s_cur.t_ping) {
        s_cur.t_ping = stamp();
    }
    s_link_ping = true;
    unlock();
}

static void ping_timeout(esp_ping_handle_t hdl, void *args)
{
}

static void ping_end(esp_ping_handle_t hdl, void *args)
{
    uint32_t sent = 0;
    esp_ping_get_profile(hdl, ESP_PING_PROF_REQUEST, &sent, sizeof(sent));
    lock();
    s_cur.ping_sent += (uint16_t)sent;
    unlock();
    xSemaphoreGive(s_ping_done);
}

static void ping_host(uint32_t ip)
{
    esp_ping_config_t cfg = ESP_PING_DEFAULT_CONFIG();
    cfg.target_addr.type = IPADDR_TYPE_V4;
    cfg.target_addr.u_addr.ip4.addr = ip;
    cfg.count = 4;
    cfg.interval_ms = 500;
    cfg.timeout_ms = 1000;
    esp_ping_callbacks_t cbs = {.on_ping_success = ping_success, .on_ping_timeout = ping_timeout, .on_ping_end = ping_end};
    esp_ping_handle_t ping;
    if (esp_ping_new_session(&cfg, &cbs, &ping) != ESP_OK) {
        return;
    }
    esp_ping_start(ping);
    xSemaphoreTake(s_ping_done, pdMS_TO_TICKS(10000));
    esp_ping_stop(ping);
    esp_ping_delete_session(ping);
}

static uint8_t probe_port(uint32_t ip, uint16_t port)
{
    int s = socket(AF_INET, SOCK_STREAM, 0);
    if (s < 0) {
        return PORT_UNTRIED;
    }
    fcntl(s, F_SETFL, O_NONBLOCK);
    struct sockaddr_in addr = {.sin_family = AF_INET, .sin_port = htons(port), .sin_addr.s_addr = ip};
    uint8_t state = PORT_SILENT;
    if (connect(s, (struct sockaddr *)&addr, sizeof(addr)) == 0) {
        state = PORT_OPEN;
    } else if (errno == EINPROGRESS) {
        fd_set w;
        FD_ZERO(&w);
        FD_SET(s, &w);
        struct timeval tv = {.tv_sec = PROBE_TIMEOUT_S};
        if (select(s + 1, NULL, &w, NULL, &tv) > 0) {
            int err = 0;
            socklen_t len = sizeof(err);
            getsockopt(s, SOL_SOCKET, SO_ERROR, &err, &len);
            state = err == 0 ? PORT_OPEN : (err == ECONNREFUSED || err == ECONNRESET) ? PORT_REFUSED : PORT_SILENT;
        }
    } else if (errno == ECONNREFUSED) {
        state = PORT_REFUSED;
    }
    close(s);
    return state;
}

/* Une fois par adresse attribuée : ping, puis une connexion TCP par port de la liste. */
static void probe_task(void *arg)
{
    for (;;) {
        uint32_t ip = 0;
        xTaskNotifyWait(0, 0, &ip, portMAX_DELAY);
        vTaskDelay(pdMS_TO_TICKS(PROBE_DELAY_MS));
        ping_host(ip);
        for (size_t i = 0; i < TRAMES_N_PROBE; i++) {
            uint8_t state = probe_port(ip, PROBE_PORTS[i]);
            lock();
            s_cur.port_state[i] = state;
            unlock();
        }
        save_session();
    }
}

/* ------------------------------------------------------------------ compte rendu ---- */

static void ip_text(uint32_t ip, char out[16])
{
    const uint8_t *b = (const uint8_t *)&ip;
    snprintf(out, 16, "%u.%u.%u.%u", b[0], b[1], b[2], b[3]);
}

static void at_text(uint32_t ms, char out[24])
{
    if (ms) {
        snprintf(out, 24, " at %" PRIu32 ".%" PRIu32 " s", ms / 1000, (ms % 1000) / 100);
    } else {
        out[0] = 0;
    }
}

static void send_session(httpd_req_t *req, const session_t *s, bool current)
{
    char line[256], a[24], b[24], c[24], ip[16];
    snprintf(line, sizeof(line), "== Session %" PRIu32 "%s, up %" PRIu32 " s\nVerdict: %s\n", s->boot,
             current ? " (current)" : "", s->last_ms / 1000, trames_verdict(s));
    httpd_resp_sendstr_chunk(req, line);
    at_text(s->t_attach, a);
    at_text(s->t_netinit, b);
    snprintf(line, sizeof(line),
             "USB: configured %u%s, detached %u, suspended %u, resumed %u; NCM init %u%s\n", s->n_attach, a,
             s->n_detach, s->n_suspend, s->n_resume, s->n_netinit, b);
    httpd_resp_sendstr_chunk(req, line);
    at_text(s->t_rx, a);
    snprintf(line, sizeof(line),
             "Frames from host: %" PRIu32 " (%" PRIu32 " bytes)%s; ARP %" PRIu32 ", IPv4 %" PRIu32 ", IPv6 %" PRIu32
             ", other %" PRIu32 "; UDP %" PRIu32 ", TCP %" PRIu32 ", ICMP %" PRIu32 "\n",
             s->rx_frames, s->rx_bytes, a, s->arp, s->ipv4, s->ipv6, s->other_eth, s->udp, s->tcp, s->icmp);
    httpd_resp_sendstr_chunk(req, line);
    snprintf(line, sizeof(line), "Host MAC %02x:%02x:%02x:%02x:%02x:%02x; source IPs:", s->host_mac[0],
             s->host_mac[1], s->host_mac[2], s->host_mac[3], s->host_mac[4], s->host_mac[5]);
    httpd_resp_sendstr_chunk(req, line);
    for (int i = 0; i < s->n_src; i++) {
        ip_text(s->src_ip[i], ip);
        snprintf(line, sizeof(line), " %s", ip);
        httpd_resp_sendstr_chunk(req, line);
    }
    httpd_resp_sendstr_chunk(req, "\nUDP ports:");
    for (int i = 0; i < s->n_udp; i++) {
        snprintf(line, sizeof(line), " %u", s->udp_port[i]);
        httpd_resp_sendstr_chunk(req, line);
    }
    httpd_resp_sendstr_chunk(req, "; TCP ports:");
    for (int i = 0; i < s->n_tcp; i++) {
        snprintf(line, sizeof(line), " %u", s->tcp_port[i]);
        httpd_resp_sendstr_chunk(req, line);
    }
    at_text(s->t_dhcp, a);
    snprintf(line, sizeof(line),
             "\nDHCP: discover %" PRIu32 ", request %" PRIu32 ", other %" PRIu32 "%s; hostname \"%s\", vendor \"%s\", "
             "options",
             s->dhcp_discover, s->dhcp_request, s->dhcp_other, a, s->hostname, s->vendor);
    httpd_resp_sendstr_chunk(req, line);
    for (int i = 0; i < s->n_params; i++) {
        snprintf(line, sizeof(line), " %u", s->params[i]);
        httpd_resp_sendstr_chunk(req, line);
    }
    ip_text(s->lease_ip, ip);
    at_text(s->t_lease, a);
    at_text(s->t_ping, c);
    snprintf(line, sizeof(line), "\nLease: %s%s; ping %u sent, %u answered%s, last %u ms\nTCP:",
             s->lease_ip ? ip : "none", a, s->ping_sent, s->ping_recv, c, s->ping_rtt_ms);
    httpd_resp_sendstr_chunk(req, line);
    static const char *const names[] = {"untried", "open", "refused", "silent"};
    for (size_t i = 0; i < TRAMES_N_PROBE; i++) {
        snprintf(line, sizeof(line), " %u %s", PROBE_PORTS[i], names[s->port_state[i] & 3]);
        httpd_resp_sendstr_chunk(req, line);
    }
    snprintf(line, sizeof(line), "\nErrors: tx %" PRIu32 ", rx without memory %" PRIu32 "\n\n", s->tx_fail,
             s->rx_nomem);
    httpd_resp_sendstr_chunk(req, line);
}

static esp_err_t report(httpd_req_t *req)
{
    httpd_resp_set_type(req, "text/plain; charset=utf-8");
    session_t cur;
    lock();
    s_cur.last_ms = stamp();
    cur = s_cur;
    xSemaphoreGive(s_lock);
    httpd_resp_sendstr_chunk(req, "dCipher NCM probe: what each USB host did with the network device.\n"
                                  "Read it from a PC: the PC itself shows up in the current session.\n\n");
    send_session(req, &cur, true);
    session_t old;
    for (uint32_t back = 1; back < MAX_SESSIONS && back < cur.boot; back++) {
        if (load_session(cur.boot - back, &old)) {
            send_session(req, &old, false);
        }
    }
    return httpd_resp_sendstr_chunk(req, NULL);
}

static esp_err_t clear(httpd_req_t *req)
{
    clear_sessions();
    lock();
    unlock(); /* marque la session courante à réécrire */
    httpd_resp_set_type(req, "text/plain; charset=utf-8");
    return httpd_resp_sendstr(req, "Stored sessions erased. The current one is kept and saved again.\n");
}

static void start_http(void)
{
    httpd_config_t cfg = HTTPD_DEFAULT_CONFIG();
    httpd_handle_t server;
    if (httpd_start(&server, &cfg) != ESP_OK) {
        return;
    }
    const httpd_uri_t root = {.uri = "/", .method = HTTP_GET, .handler = report};
    const httpd_uri_t erase = {.uri = "/clear", .method = HTTP_GET, .handler = clear};
    httpd_register_uri_handler(server, &root);
    httpd_register_uri_handler(server, &erase);
}

/* ------------------------------------------------------------------- LED ---- */

static void led_task(void *arg)
{
    for (uint32_t tick = 0;; tick++) { /* 50 ms par pas */
        bool on;
        if (s_link_ping) {
            on = tick % 40 >= 2; /* fixe, coupure de 100 ms toutes les 2 s */
        } else if (s_link_lease) {
            on = true;
        } else if (s_link_rx) {
            on = tick % 4 < 2; /* 5 Hz */
        } else if (s_mounted) {
            on = tick % 20 < 10; /* 1 Hz */
        } else {
            on = false;
        }
        gpio_set_level(LED_GPIO, on ? 0 : 1);
        if (tick % (SAVE_PERIOD_MS / 50) == 0 && s_dirty) {
            save_session();
        }
        vTaskDelay(pdMS_TO_TICKS(50));
    }
}

static void pins_init(void)
{
    const gpio_num_t pins[] = {CAN_TX_GPIO, RS485_EN_GPIO, LED_GPIO};
    const int levels[] = {1, 0, 1};
    for (int i = 0; i < 3; i++) {
        gpio_reset_pin(pins[i]);
        gpio_set_level(pins[i], levels[i]);
        gpio_set_direction(pins[i], GPIO_MODE_OUTPUT);
    }
}

void app_main(void)
{
    pins_init();
    esp_err_t err = nvs_flash_init();
    if (err == ESP_ERR_NVS_NO_FREE_PAGES || err == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        nvs_flash_erase();
        nvs_flash_init();
    }
    s_lock = xSemaphoreCreateMutex();
    s_ping_done = xSemaphoreCreateBinary();
    s_cur.version = TRAMES_RECORD_VERSION;
    s_cur.boot = next_boot();
    save_session(); /* la session existe même si l'hôte ne fait rien */

    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());
    xTaskCreate(probe_task, "probe", 4096, NULL, 4, &s_probe_task);
    xTaskCreate(led_task, "led", 3072, NULL, 3, NULL);
    if (start_network() != ESP_OK) {
        ESP_LOGE(TAG, "network start failed");
        return;
    }
    start_http();
}
