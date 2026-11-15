#include "tcarchive.h"

#include <string.h>

/*
 * Point de reprise, un bloc : signature, version, identifiant, nombre de secteurs, génération, tête, numéros, secteurs
 * écrasés, CRC des 36 premiers octets. Génération paire au bloc 0, impaire au bloc 1 : une écriture coupée n'abîme que
 * la copie qu'elle remplaçait.
 *
 * En-tête de secteur, 32 octets : signature, identifiant, numéro, capture, longueur utile, drapeaux, 0, CRC des 20
 * premiers octets et des données, puis 0xFF.
 */
#define SB_MAGIC 0x42534344u     /* « DCSB » */
#define SECTOR_MAGIC 0x52414344u /* « DCAR » */
#define SB_VERSION 1u
#define SB_CRC_OFF 36u
#define SECTOR_CRC_OFF 20u
/* Adresses de bloc sur 32 bits : au-delà de 2 To, le reste de la carte est ignoré. */
#define MAX_SECTORS ((UINT32_MAX - TA_DATA_LBA) / TA_SECTOR_BLOCKS)

static void put16(uint8_t *p, uint16_t v)
{
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8);
}

static void put32(uint8_t *p, uint32_t v)
{
    for (int i = 0; i < 4; i++) {
        p[i] = (uint8_t)(v >> (8 * i));
    }
}

static uint16_t get16(const uint8_t *p)
{
    return (uint16_t)(p[0] | (p[1] << 8));
}

static uint32_t get32(const uint8_t *p)
{
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

/* CRC enchaîné, comme zlib.crc32(données, crc_précédent) côté NAS. */
static uint32_t crc_more(uint32_t crc, const uint8_t *p, size_t n)
{
    crc = ~crc;
    while (n--) {
        crc ^= *p++;
        for (int k = 0; k < 8; k++) {
            crc = (crc >> 1) ^ (0xEDB88320u & (0u - (crc & 1u)));
        }
    }
    return ~crc;
}

static uint32_t sector_lba(uint32_t index)
{
    return TA_DATA_LBA + index * TA_SECTOR_BLOCKS;
}

/* Place du secteur `seq` dans l'anneau ; valable si `seq` est parmi les `sectors` derniers écrits. */
static uint32_t index_of(const ta_t *a, uint32_t seq)
{
    return (a->head + a->sectors - (a->next_seq - seq)) % a->sectors;
}

/* ------------------------------------------------------------------------------------------ point de reprise ---- */

typedef struct {
    uint32_t card_id, sectors, generation, head, next_seq, sent_seq, overwritten;
} sb_t;

typedef enum { SB_UNREADABLE, SB_INVALID, SB_VALID } sb_read_t;

static sb_read_t read_sb(ta_t *a, uint32_t copy, sb_t *sb)
{
    uint8_t *b = a->io;
    if (!a->dev.read(a->dev.ctx, copy, b, 1)) {
        return SB_UNREADABLE;
    }
    if (get32(b) != SB_MAGIC || get32(b + 4) != SB_VERSION || crc_more(0, b, SB_CRC_OFF) != get32(b + SB_CRC_OFF)) {
        return SB_INVALID;
    }
    *sb = (sb_t){
        .card_id = get32(b + 8),
        .sectors = get32(b + 12),
        .generation = get32(b + 16),
        .head = get32(b + 20),
        .next_seq = get32(b + 24),
        .sent_seq = get32(b + 28),
        .overwritten = get32(b + 32),
    };
    bool sane = sb->card_id != 0 && sb->sectors == a->sectors && sb->head < sb->sectors && sb->next_seq != 0 &&
                sb->sent_seq <= sb->next_seq;
    return sane ? SB_VALID : SB_INVALID;
}

bool ta_checkpoint(ta_t *a)
{
    a->generation++;
    uint8_t *b = a->io;
    memset(b, 0, TA_BLOCK);
    put32(b, SB_MAGIC);
    put32(b + 4, SB_VERSION);
    put32(b + 8, a->card_id);
    put32(b + 12, a->sectors);
    put32(b + 16, a->generation);
    put32(b + 20, a->head);
    put32(b + 24, a->next_seq);
    put32(b + 28, a->sent_seq);
    put32(b + 32, a->overwritten);
    put32(b + SB_CRC_OFF, crc_more(0, b, SB_CRC_OFF));
    bool ok = a->dev.write(a->dev.ctx, a->generation & 1u, b, 1);
    if (ok) {
        a->since_checkpoint = 0;
        a->sent_saved = a->sent_seq;
    }
    return ok;
}

/* ---------------------------------------------------------------------------------------------- secteurs ---- */

/* Secteur dans a->io : celui qu'on attend, entier ? */
static bool sector_valid(const ta_t *a, uint32_t seq)
{
    const uint8_t *h = a->io;
    uint16_t len = get16(h + 16);
    if (get32(h) != SECTOR_MAGIC || get32(h + 4) != a->card_id || get32(h + 8) != seq || len > TA_SECTOR_PAYLOAD) {
        return false;
    }
    uint32_t crc = crc_more(crc_more(0, h, SECTOR_CRC_OFF), h + TA_SECTOR_HEADER, len);
    return crc == get32(h + SECTOR_CRC_OFF);
}

static bool read_at(ta_t *a, uint32_t index, uint32_t seq)
{
    return a->dev.read(a->dev.ctx, sector_lba(index), a->io, TA_SECTOR_BLOCKS) && sector_valid(a, seq);
}

bool ta_mount(ta_t *a, const ta_dev_t *dev, uint8_t *io, uint32_t new_card_id)
{
    memset(a, 0, sizeof(*a));
    a->dev = *dev;
    a->io = io;
    if (dev->blocks < TA_DATA_LBA + 2u * TA_SECTOR_BLOCKS) {
        return false;
    }
    uint64_t n = (dev->blocks - TA_DATA_LBA) / TA_SECTOR_BLOCKS;
    a->sectors = n > MAX_SECTORS ? MAX_SECTORS : (uint32_t)n;
    sb_t best = {0}, sb;
    bool found = false, unreadable = false;
    for (uint32_t copy = 0; copy < 2; copy++) {
        sb_read_t r = read_sb(a, copy, &sb);
        unreadable = unreadable || r == SB_UNREADABLE;
        if (r == SB_VALID && (!found || sb.generation > best.generation)) {
            best = sb;
            found = true;
        }
    }
    if (!found) {
        if (unreadable) {
            return false; /* une carte qu'on ne lit pas ne se formate pas */
        }
        a->card_id = new_card_id != 0 ? new_card_id : 1u;
        a->next_seq = 1;
        a->sent_seq = 1;
        a->formatted = true;
        return ta_checkpoint(a) && ta_checkpoint(a); /* les deux copies : plus rien d'un usage précédent */
    }
    a->card_id = best.card_id;
    a->generation = best.generation;
    a->head = best.head;
    a->next_seq = best.next_seq;
    a->sent_seq = best.sent_seq;
    a->sent_saved = best.sent_seq;
    a->overwritten = best.overwritten;
    while (a->rolled < a->sectors && read_at(a, a->head, a->next_seq)) {
        a->head = (a->head + 1) % a->sectors;
        a->next_seq++;
        a->rolled++;
    }
    if (a->next_seq - a->sent_seq > a->sectors) {
        a->overwritten += a->next_seq - a->sent_seq - a->sectors;
        a->sent_seq = a->next_seq - a->sectors;
    }
    return a->rolled == 0 || ta_checkpoint(a);
}

bool ta_write(ta_t *a, uint32_t session, uint8_t flags, const void *payload, uint32_t len)
{
    if (len > TA_SECTOR_PAYLOAD) {
        len = TA_SECTOR_PAYLOAD;
    }
    /* Le secteur qui va être écrasé est envoyé, mais le dernier point de reprise le croit encore à envoyer : le montage
     * le compterait comme perdu. ta_mark_sent n'écrit pas de point de reprise à chaque envoi. */
    if (a->next_seq - a->sent_saved >= a->sectors && a->sent_saved != a->sent_seq) {
        ta_checkpoint(a);
    }
    if (a->next_seq - a->sent_seq >= a->sectors) {
        bool noted = a->sent_saved == a->sent_seq;
        a->sent_seq = a->next_seq - a->sectors + 1; /* carte pleine de secteurs non envoyés : le plus ancien part */
        a->overwritten++;
        if (noted) {
            a->sent_saved = a->sent_seq; /* le montage refait ce décompte de lui-même : rien de plus à noter */
        }
    }
    uint8_t *h = a->io;
    memset(h, 0xFF, TA_SECTOR_HEADER);
    put32(h, SECTOR_MAGIC);
    put32(h + 4, a->card_id);
    put32(h + 8, a->next_seq);
    put32(h + 12, session);
    put16(h + 16, (uint16_t)len);
    h[18] = flags;
    h[19] = 0;
    memcpy(h + TA_SECTOR_HEADER, payload, len);
    memset(h + TA_SECTOR_HEADER + len, 0, TA_SECTOR_PAYLOAD - len);
    put32(h + SECTOR_CRC_OFF, crc_more(crc_more(0, h, SECTOR_CRC_OFF), h + TA_SECTOR_HEADER, len));
    bool ok = a->dev.write(a->dev.ctx, sector_lba(a->head), h, TA_SECTOR_BLOCKS);
    a->head = (a->head + 1) % a->sectors;
    a->next_seq++;
    a->since_checkpoint++;
    if (!ok) {
        a->write_errors++;
        a->since_checkpoint = TA_CHECKPOINT_EVERY; /* le montage s'arrêterait sur ce secteur : reprise dès que possible */
        return false;
    }
    /* Petite carte : un point de reprise avant d'en avoir fait le tour, sinon le montage ne retrouverait rien. */
    if (a->since_checkpoint >= TA_CHECKPOINT_EVERY || 2u * a->since_checkpoint >= a->sectors) {
        ta_checkpoint(a);
    }
    return true;
}

uint32_t ta_unsent(const ta_t *a)
{
    return a->next_seq - a->sent_seq;
}

bool ta_read(ta_t *a, uint32_t seq)
{
    if (a->sectors == 0 || seq >= a->next_seq || a->next_seq - seq > a->sectors) {
        return false;
    }
    return read_at(a, index_of(a, seq), seq);
}

bool ta_mark_sent(ta_t *a, uint32_t upto)
{
    if (upto > a->next_seq) {
        upto = a->next_seq;
    }
    if (upto <= a->sent_seq) {
        return true;
    }
    a->sent_seq = upto;
    return a->sent_seq - a->sent_saved < TA_CHECKPOINT_EVERY || ta_checkpoint(a);
}

bool ta_skip(ta_t *a, uint32_t seq)
{
    if (seq != a->sent_seq || seq >= a->next_seq) {
        return false;
    }
    a->skipped++;
    return ta_mark_sent(a, seq + 1);
}

/* ------------------------------------------------------------------------------------- contrôle de capacité ---- */

#define PROBE_BASE 3u   /* hors des points de reprise, sous toute vraie capacité */
#define PROBE_SWEEP 64u /* positions régulières */

static uint32_t probe_positions(uint64_t blocks, uint32_t *lba)
{
    uint64_t top = blocks < UINT32_MAX ? blocks : UINT32_MAX;
    uint32_t n = 0;
    lba[n++] = PROBE_BASE;
    for (uint32_t bit = 11; bit < 32 && PROBE_BASE + ((uint64_t)1 << bit) < top; bit++) {
        lba[n++] = PROBE_BASE + (1u << bit); /* fausse carte de 2^k blocs : toutes retombent sur PROBE_BASE */
    }
    for (uint32_t k = 1; k < PROBE_SWEEP; k++) {
        lba[n++] = (uint32_t)(top / PROBE_SWEEP * k + 5u);
    }
    lba[n++] = (uint32_t)(top - 1u);
    return n;
}

static void probe_pattern(uint8_t *b, uint32_t lba, uint32_t nonce)
{
    uint32_t x = lba * 2654435761u ^ nonce;
    for (uint32_t i = 0; i < TA_BLOCK; i += 4) {
        x = x * 1664525u + 1013904223u;
        put32(b + i, x);
    }
    put32(b, 0x42525044u); /* « DPRB » */
    put32(b + 4, lba);
    put32(b + 8, nonce);
}

int32_t ta_probe(const ta_dev_t *dev, uint8_t *io, uint32_t nonce, uint32_t *positions)
{
    static uint32_t lba[TA_PROBE_MAX];
    if (dev->blocks < TA_DATA_LBA + 2u * TA_SECTOR_BLOCKS) {
        return -1;
    }
    uint32_t n = probe_positions(dev->blocks, lba);
    *positions = n;
    for (uint32_t i = 0; i < n; i++) {
        probe_pattern(io, lba[i], nonce);
        if (!dev->write(dev->ctx, lba[i], io, 1)) {
            return -1;
        }
    }
    int32_t bad = 0;
    uint8_t want[TA_BLOCK];
    for (uint32_t i = 0; i < n; i++) {
        probe_pattern(want, lba[i], nonce);
        if (!dev->read(dev->ctx, lba[i], io, 1) || memcmp(io, want, TA_BLOCK) != 0) {
            bad++;
        }
    }
    memset(io, 0, 2 * TA_BLOCK);
    return dev->write(dev->ctx, 0, io, 2) ? bad : -1;
}

/* ------------------------------------------------------------------------------------------ flash interne ---- */

#define FLASH_SB_SECTORS 2u /* un secteur de flash par copie du point de reprise */

static bool flash_offset(const ta_flash_t *f, uint32_t lba, uint32_t count, uint32_t *off)
{
    if (lba < FLASH_SB_SECTORS && count == 1) {
        *off = lba * TA_SECTOR_SIZE;
        return true;
    }
    if (lba < TA_DATA_LBA) {
        return false;
    }
    uint64_t start = (uint64_t)FLASH_SB_SECTORS * TA_SECTOR_SIZE + (uint64_t)(lba - TA_DATA_LBA) * TA_BLOCK;
    if (start + (uint64_t)count * TA_BLOCK > f->size) {
        return false;
    }
    *off = (uint32_t)start;
    return true;
}

static bool flash_read(void *ctx, uint32_t lba, void *buf, uint32_t count)
{
    ta_flash_t *f = ctx;
    uint32_t off;
    return flash_offset(f, lba, count, &off) && f->read(f->ctx, off, buf, (size_t)count * TA_BLOCK);
}

static bool flash_write(void *ctx, uint32_t lba, const void *buf, uint32_t count)
{
    ta_flash_t *f = ctx;
    uint32_t off;
    bool whole = lba < FLASH_SB_SECTORS || (count == TA_SECTOR_BLOCKS && (lba - TA_DATA_LBA) % TA_SECTOR_BLOCKS == 0);
    return whole && flash_offset(f, lba, count, &off) && f->erase(f->ctx, off) &&
           f->write(f->ctx, off, buf, (size_t)count * TA_BLOCK);
}

void ta_flash_dev(ta_dev_t *dev, ta_flash_t *flash)
{
    uint32_t sectors = flash->size / TA_SECTOR_SIZE;
    uint32_t data = sectors > FLASH_SB_SECTORS ? sectors - FLASH_SB_SECTORS : 0;
    *dev = (ta_dev_t){
        .ctx = flash,
        .blocks = data == 0 ? 0 : TA_DATA_LBA + (uint64_t)data * TA_SECTOR_BLOCKS,
        .read = flash_read,
        .write = flash_write,
    };
}

/* ------------------------------------------------------------------------------------------- écriture au fil ---- */

static void submit(ta_stream_t *s, uint32_t len)
{
    s->submit(s->ctx, s->buf, len, s->session, s->flags);
    s->flags = 0;
    s->buf = NULL;
    s->used = 0;
}

static void close_buffer(ta_stream_t *s)
{
    if (s->buf == NULL) {
        return;
    }
    if (s->used > 0) {
        submit(s, s->used);
    } else {
        s->release(s->ctx, s->buf);
        s->buf = NULL;
    }
}

void ta_stream_begin(ta_stream_t *s, uint32_t session)
{
    close_buffer(s);
    s->session = session;
    s->flags = TA_FLAG_FIRST;
    s->broken = false;
    s->dropped = 0;
}

static bool lose(ta_stream_t *s)
{
    close_buffer(s); /* ce qui est déjà là ne contient que des enregistrements entiers */
    s->broken = true;
    s->dropped++;
    return false;
}

bool ta_stream_append(ta_stream_t *s, const void *data, size_t len)
{
    if (s->session == 0 || s->broken) {
        s->dropped++;
        return false;
    }
    if (s->buf == NULL && (s->buf = s->take(s->ctx)) == NULL) {
        return lose(s);
    }
    const uint8_t *p = data;
    size_t room = TA_SECTOR_PAYLOAD - s->used;
    if (len > room) {
        uint8_t *next = s->take(s->ctx); /* la suite de l'enregistrement a sa place avant d'en écrire le début */
        if (next == NULL) {
            return lose(s);
        }
        memcpy(s->buf + s->used, p, room);
        submit(s, TA_SECTOR_PAYLOAD);
        s->buf = next;
        p += room;
        len -= room;
    }
    memcpy(s->buf + s->used, p, len);
    s->used += (uint32_t)len;
    if (s->used == TA_SECTOR_PAYLOAD) {
        submit(s, TA_SECTOR_PAYLOAD);
    }
    return true;
}

void ta_stream_end(ta_stream_t *s)
{
    close_buffer(s);
    s->session = 0;
    s->broken = false;
}
