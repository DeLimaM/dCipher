/* Host tests of the firmware update manifest and of the decision to install. */
#include "tripota.h"

#include <stdio.h>
#include <string.h>

static int failures;
static int checks;

#define CHECK(cond)                                                                                                    \
    do {                                                                                                               \
        checks++;                                                                                                      \
        if (!(cond)) {                                                                                                 \
            failures++;                                                                                                \
            fprintf(stderr, "%s:%d: failed: %s\n", __FILE__, __LINE__, #cond);                                         \
        }                                                                                                              \
    } while (0)

#define SHA "00112233445566778899aabbccddeeff00112233445566778899aabbccddeeff"
#define GOOD "dcipher-firmware 1\nversion auto-27-wican\nsize 1234567\nsha256 " SHA "\nend\n"

static bool parse(const char *text, tota_manifest_t *out)
{
    return tota_parse(text, strlen(text), out);
}

static void test_parse(void)
{
    tota_manifest_t m;
    CHECK(parse(GOOD, &m));
    CHECK(strcmp(m.version, "auto-27-wican") == 0 && m.size == 1234567u);
    CHECK(m.sha256[0] == 0x00 && m.sha256[1] == 0x11 && m.sha256[15] == 0xFF && m.sha256[31] == 0xFF);
    /* CRLF, unknown directive from a newer NAS, no newline after end, anything after end ignored */
    CHECK(parse("dcipher-firmware 1\r\nsigned rsa3072\r\nversion v\r\nsize 1\r\nsha256 " SHA "\r\nend", &m));
    CHECK(strcmp(m.version, "v") == 0 && m.size == 1u);
    CHECK(parse(GOOD "version other\n", &m) && strcmp(m.version, "auto-27-wican") == 0);
}

static void test_refused(void)
{
    tota_manifest_t m = {.version = "untouched"};
    const char *bad[] = {
        "",
        "dcipher-firmware 2\nversion v\nsize 1\nsha256 " SHA "\nend\n",            /* format */
        "version v\nsize 1\nsha256 " SHA "\nend\n",                                /* no header */
        "dcipher-firmware 1\nsize 1\nsha256 " SHA "\nend\n",                       /* no version */
        "dcipher-firmware 1\nversion v\nsha256 " SHA "\nend\n",                    /* no size */
        "dcipher-firmware 1\nversion v\nsize 1\nend\n",                            /* no hash */
        "dcipher-firmware 1\nversion v\nsize 1\nsha256 " SHA "\n",                 /* no end: cut */
        "dcipher-firmware 1\nversion a b\nsize 1\nsha256 " SHA "\nend\n",          /* space in the version */
        "dcipher-firmware 1\nversion \nsize 1\nsha256 " SHA "\nend\n",             /* empty version */
        "dcipher-firmware 1\nversion 0123456789012345678901234567890123\nsize 1\nsha256 " SHA "\nend\n", /* long */
        "dcipher-firmware 1\nversion v\x01\nsize 1\nsha256 " SHA "\nend\n",        /* control character */
        "dcipher-firmware 1\nversion v\nsize 0\nsha256 " SHA "\nend\n",            /* empty image */
        "dcipher-firmware 1\nversion v\nsize 12a\nsha256 " SHA "\nend\n",          /* not a number */
        "dcipher-firmware 1\nversion v\nsize 1234567890\nsha256 " SHA "\nend\n",   /* 10 digits */
        "dcipher-firmware 1\nversion v\nsize 1\nsha256 0011\nend\n",                /* short hash */
        "dcipher-firmware 1\nversion v\nsize 1\nsha256 " SHA "\nsha256 zz" SHA "\nend\n",
        "dcipher-firmware 1\nversion v\nsize 1\nsha256 G0112233445566778899aabbccddeeff00112233445566778899aabbccddeeff\n"
        "end\n",
        "dcipher-firmware 1\nversion v\nsize 1\nsha256 0G112233445566778899aabbccddeeff00112233445566778899aabbccddeeff\n"
        "end\n",
        "dcipher-firmware 1\nversion v\nsize 1\nsha256 00112233445566778899AABBCCDDEEFF00112233445566778899aabbccddeeff\n"
        "end\n", /* upper case: the NAS writes lower case */
    };
    for (size_t i = 0; i < sizeof(bad) / sizeof(bad[0]); i++) {
        CHECK(!parse(bad[i], &m));
    }
    char big[TOTA_MAX_TEXT + 2];
    memset(big, ' ', sizeof(big));
    memcpy(big, GOOD, strlen(GOOD));
    CHECK(!tota_parse(big, sizeof(big), &m));
    CHECK(strcmp(m.version, "untouched") == 0);
}

static void test_decide(void)
{
    tota_manifest_t m;
    CHECK(parse(GOOD, &m));
    CHECK(tota_decide(&m, "auto-27-wican", "", 0x200000u) == TOTA_NONE);
    CHECK(tota_decide(&m, "auto-26-wican", "auto-27-wican", 0x200000u) == TOTA_REJECTED);
    CHECK(tota_decide(&m, "auto-26-wican", "", 1000000u) == TOTA_TOO_BIG);
    CHECK(tota_decide(&m, "auto-26-wican", "", 1234567u) == TOTA_INSTALL);
    CHECK(tota_decide(&m, "auto-26-wican", "auto-25-wican", 0x200000u) == TOTA_INSTALL);
    CHECK(strcmp(tota_decision_name(TOTA_INSTALL), "install") == 0);
    CHECK(strcmp(tota_decision_name(TOTA_NONE), "current") == 0);
    CHECK(strcmp(tota_decision_name((tota_decision_t)9), "?") == 0);
}

int main(void)
{
    test_parse();
    test_refused();
    test_decide();
    printf("%d checks, %d failure(s)\n", checks, failures);
    return failures != 0;
}
