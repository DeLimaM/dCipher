/* Généré par tools/gen_tables.py depuis definitions.yaml : ne pas modifier à la main. */
#pragma once

/* Liste d'interrogation de secours, au format servi par le NAS (GET /api/poll?format=text) :
 * la carte s'en sert tant qu'elle n'en a reçu aucune. */
#define TC_POLL_PLAN_DEFAULT \
    "dcipher-poll 1\n" \
    "etag d6a0c2ccf70a2934\n" \
    "version 2026-11-11.1\n" \
    "ecu 7E0 7E8 55\n" \
    "timing 50 200\n" \
    "engine 186 0 2 2400\n" \
    "req 01 0C 500\n" \
    "req 01 0D 500\n" \
    "req 01 0B 500\n" \
    "req 01 4F 10000\n" \
    "req 01 10 500\n" \
    "req 01 5E 500\n" \
    "req 01 04 1000\n" \
    "req 01 49 1000\n" \
    "req 01 23 1000\n" \
    "req 01 05 2000\n" \
    "req 01 0F 2000\n" \
    "req 01 5C 5000\n" \
    "req 01 46 10000\n" \
    "req 01 33 10000\n" \
    "req 01 42 5000\n" \
    "req 01 2F 10000\n" \
    "req 22 2806 1000\n" \
    "req 22 2401 1000\n" \
    "req 22 2402 1000\n" \
    "req 22 2004 1000\n" \
    "req 22 240B 5000\n" \
    "req 22 2002 5000\n" \
    "req 22 2007 5000\n" \
    "req 22 242C 10000\n" \
    "req 22 2481 10000\n" \
    "end 25\n"
