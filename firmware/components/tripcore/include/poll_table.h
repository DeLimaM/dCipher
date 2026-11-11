/* Généré par tools/gen_tables.py depuis definitions.yaml : ne pas modifier à la main. */
#pragma once

#include "tripcore.h"

#define TC_DEFS_VERSION "2026-11-11.1"

/* Requêtes de lecture (service, identifiant, période en ms), dans l'ordre du fichier. */
static const tc_poll_entry_t TC_POLL_TABLE[] = {
    {0x01, 0x0C, 500}, /* rpm */
    {0x01, 0x0D, 500}, /* speed */
    {0x01, 0x0B, 500}, /* map_kpa */
    {0x01, 0x4F, 10000}, /* map_max_kpa */
    {0x01, 0x10, 500}, /* maf */
    {0x01, 0x5E, 500}, /* fuel_rate */
    {0x01, 0x04, 1000}, /* load */
    {0x01, 0x49, 1000}, /* pedal */
    {0x01, 0x23, 1000}, /* rail_kpa */
    {0x01, 0x05, 2000}, /* coolant */
    {0x01, 0x0F, 2000}, /* intake_temp */
    {0x01, 0x5C, 5000}, /* oil_pid */
    {0x01, 0x46, 10000}, /* ambient_temp */
    {0x01, 0x33, 10000}, /* baro_kpa */
    {0x01, 0x42, 5000}, /* battery */
    {0x01, 0x2F, 10000}, /* fuel_level */
    {0x22, 0x2806, 1000}, /* fuel_qty_mg */
    {0x22, 0x2401, 1000}, /* boost_mbar */
    {0x22, 0x2402, 1000}, /* boost_sp_hpa */
    {0x22, 0x2004, 1000}, /* torque_nm */
    {0x22, 0x240B, 5000}, /* map_mbar */
    {0x22, 0x2002, 5000}, /* rpm_ddt */
    {0x22, 0x2007, 5000}, /* oil_temp */
    {0x22, 0x242C, 10000}, /* soot_g */
    {0x22, 0x2481, 10000}, /* regen_ok */
};

/* Trames diffusées gardées (identifiant, intervalle minimal en ms). */
static const tc_keep_t TC_KEEP_TABLE[] = {
    {0x12E, 100}, /* lat_g, long_g, yaw_rate */
    {0x186, 100}, /* rpm_can, torque_can, pedal_pct */
    {0x350, 100}, /* brake_switch, vehicle_minutes */
    {0x352, 100}, /* brake_pressure */
    {0x354, 200}, /* speed_can */
    {0x3B7, 0}, /* ambient_can */
    {0x5D7, 5000}, /* odometer */
    {0x5DA, 0}, /* coolant_can */
    {0x5DE, 0}, /* eco_mode */
    {0x646, 0}, /* trip_l100, trip_km, trip_fuel_l */
    {0x66A, 0}, /* fuel_counter */
};
