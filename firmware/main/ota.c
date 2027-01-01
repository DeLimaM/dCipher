/*
 * Firmware updates over the air, from the NAS (GET /api/firmware, docs/protocols.md).
 *
 * - the image goes into the slot not running, which checks it, signature included: only an image signed with the key
 *   of the running one is accepted (board_ota_end);
 * - the NAS manifest gives its size and SHA-256, checked as it arrives: a cut download is never installed;
 * - the new image boots in "pending verify" state: it confirms itself (ota_confirm) once the NAS has accepted its
 *   token. Any restart before that, wake-up from sleep included, makes the bootloader go back to the previous image;
 * - the image the bootloader rolled back is never installed again, whatever the NAS keeps serving;
 * - a crash while installing puts that version aside until the next power-on: the mark is in RTC memory, kept
 *   across restarts and sleep, lost when power goes;
 * - an image to install, seen when a session opens, over any network (ota_peek), holds sleep back while that link
 *   lasts (sleep_mode_hold), up to the limit in tripsleep.h: the installation itself waits for the end of the
 *   capture and of the upload.
 */
#include "ota.h"

#include <inttypes.h>
#include <stdio.h>
#include <string.h>

#include "board.h"
#include "esp_attr.h"
#include "machine.h"
#include "psa/crypto.h"
#include "tripota.h"

#define OTA_HTTP_TIMEOUT_MS 30000
#define OTA_READ_SIZE 4096
#define ATTEMPT_MAGIC 0x4F544121u /* "OTA!": installation under way */
#define CRASHED_MAGIC 0x4F54412Du /* "OTA-": that installation crashed */

static bool s_pending;                       /* running image not confirmed yet */
static char s_rejected[TOTA_VERSION_SIZE];   /* image rolled back by the bootloader */
static char s_failed[TOTA_VERSION_SIZE];     /* image whose download or check failed: not tried again before a boot */
static const char *s_last = "not checked";   /* last check, for the status */
static bool s_offer;                         /* the NAS serves an image to install: ota_peek, cleared by ota_check */
static uint8_t s_buf[OTA_READ_SIZE];         /* network task only */
/* Version being installed, or whose installation crashed; arbitrary content on a power-on (hence the magic). */
static RTC_NOINIT_ATTR uint32_t s_attempt_magic;
static RTC_NOINIT_ATTR char s_attempt[TOTA_VERSION_SIZE];

void ota_start(void)
{
    if (s_attempt_magic == ATTEMPT_MAGIC || s_attempt_magic == CRASHED_MAGIC) {
        s_attempt[sizeof(s_attempt) - 1] = '\0';
        s_last = "crashed while installing";
        s_attempt_magic = CRASHED_MAGIC;
    } else {
        s_attempt_magic = 0;
    }
    s_pending = board_ota_pending();
    board_ota_rejected(s_rejected, sizeof(s_rejected));
}

void ota_confirm(void)
{
#ifndef DCIPHER_ROLLBACK_TEST /* rollback test image (CMakeLists.txt): never confirmed */
    if (s_pending && board_ota_confirm()) {
        s_pending = false;
    }
#endif
}

/* The NAS manifest; false if absent (404: nothing published) or unreadable. */
static bool fetch_manifest(ota_client_fn client_for, tota_manifest_t *m)
{
    board_http_t *c = client_for("/api/firmware?format=text", BOARD_HTTP_GET);
    if (c == NULL) {
        return false;
    }
    char text[TOTA_MAX_TEXT];
    int len;
    int status = board_http_get_text(c, text, sizeof(text), &len);
    if (status != 200) {
        s_last = status == 404 ? "nothing published" : "manifest unreachable";
        return false;
    }
    if (len < 0 || !tota_parse(text, (size_t)len, m)) {
        s_last = "manifest refused";
        return false;
    }
    return true;
}

/* Downloads the image into the update slot; true if complete, with the manifest's size and hash, and accepted by
 * board_ota_end. `*stopped`: false returned because `go_on` stopped it, not because of the image or the link. */
static bool download(ota_client_fn client_for, ota_continue_fn go_on, const tota_manifest_t *m, bool *stopped)
{
    /* Asked again after the manifest, before the slot is erased (seconds of flash work), and after it. */
    bool allowed = go_on();
    board_http_t *c = allowed ? client_for("/api/firmware/image", BOARD_HTTP_GET) : NULL;
    if (c == NULL) {
        *stopped = !allowed || !go_on(); /* client_for refuses too once the network is no longer allowed */
        s_last = *stopped ? "download stopped (network not allowed)" : "download failed";
        return false;
    }
    board_http_set_timeout(c, OTA_HTTP_TIMEOUT_MS);
    psa_hash_operation_t hash = PSA_HASH_OPERATION_INIT;
    uint32_t received = 0;
    /* The slot is erased (seconds) before the request: nothing waits on an open connection meanwhile. */
    bool ok = board_ota_begin(m->size) && psa_hash_setup(&hash, PSA_ALG_SHA_256) == PSA_SUCCESS;
    *stopped = ok && !go_on();
    ok = ok && !*stopped && board_http_stream(c) == (int64_t)m->size && board_http_status(c) == 200;
    while (ok && received < m->size) {
        if (!go_on()) {
            *stopped = true;
            ok = false;
            break;
        }
        int got = board_http_read(c, s_buf, sizeof(s_buf));
        ok = got > 0 && received + (uint32_t)got <= m->size &&
             psa_hash_update(&hash, s_buf, (size_t)got) == PSA_SUCCESS && board_ota_write(s_buf, (size_t)got);
        received += ok ? (uint32_t)got : 0;
    }
    board_http_end(c);
    uint8_t digest[32];
    size_t digest_len = 0;
    ok = ok && psa_hash_finish(&hash, digest, sizeof(digest), &digest_len) == PSA_SUCCESS &&
         memcmp(digest, m->sha256, sizeof(digest)) == 0;
    psa_hash_abort(&hash);
    /* A request that failed once the network was no longer allowed is not held against the image. */
    *stopped = *stopped || (!ok && !go_on());
    if (!ok) {
        s_last = *stopped ? "download stopped (network not allowed)" : "download failed";
        board_ota_abort();
        return false;
    }
    if (!board_ota_end()) { /* malformed image or bad signature */
        s_last = "image refused";
        return false;
    }
    return true;
}

/* Whether the image served by the NAS is to be installed here: the one decision behind both ota_peek and ota_check,
 * so that sleep never waits for an image the board would then refuse. Fills *m when true. */
static bool wanted(ota_client_fn client_for, tota_manifest_t *m)
{
    if (s_pending || !fetch_manifest(client_for, m)) {
        return false; /* an image not yet confirmed never installs another one */
    }
    size_t slot_size;
    if (!board_ota_slot(&slot_size)) {
        s_last = "no update slot";
        return false;
    }
    tota_decision_t d = tota_decide(m, board_firmware_version(), s_rejected, slot_size);
    bool crashed = s_attempt_magic == CRASHED_MAGIC && strcmp(m->version, s_attempt) == 0;
    if (d == TOTA_INSTALL && (crashed || strcmp(m->version, s_failed) == 0)) {
        return false; /* s_last keeps the reason given when that version failed */
    }
    s_last = tota_decision_name(d);
    return d == TOTA_INSTALL;
}

bool ota_peek(ota_client_fn client_for)
{
    tota_manifest_t m;
    s_offer = wanted(client_for, &m);
    return s_offer;
}

bool ota_check(ota_client_fn client_for, ota_continue_fn go_on)
{
    tota_manifest_t m;
    s_offer = false; /* installed or not, nothing is left to wait for on this boot */
    if (!wanted(client_for, &m)) {
        return false;
    }
    snprintf(s_attempt, sizeof(s_attempt), "%s", m.version);
    s_attempt_magic = ATTEMPT_MAGIC;
    bool stopped = false;
    machine_updating(true); /* until the restart once installed */
    bool installed = download(client_for, go_on, &m, &stopped) && board_ota_boot_next();
    s_attempt_magic = 0;
    if (!installed) {
        machine_updating(false);
        if (!stopped) {
            snprintf(s_failed, sizeof(s_failed), "%s", m.version); /* not tried again before a boot */
        }
        return false;
    }
    s_last = "installed";
    return true;
}

size_t ota_status_json(char *out, size_t size)
{
    int n = snprintf(out, size, ",\"ota\":{\"pending\":%s,\"offered\":%s,\"rejected\":\"%s\",\"last\":\"%s\"}",
                     s_pending ? "true" : "false", s_offer ? "true" : "false", s_rejected, s_last);
    return n > 0 && (size_t)n < size ? (size_t)n : 0;
}
