/*
 * Values file: the decoded signals that the dashboard (dash.c) shows, one record of VALUES_SIZE bytes that the
 * producer rewrites in place, so that its sectors never move on the USB key.
 *
 *   DCV1 <seq>\n
 *   <key> <value>\n          one line per value, any order; keys from VALUE_LIST, unknown keys are skipped
 *   END <seq> <sum>\n
 *   \n ...                   padding up to VALUES_SIZE
 *
 * <seq> is a decimal counter (1 to 4294967295) that the producer changes with every record; the reader shows a
 * record only when the two copies agree, so a record read while it was being rewritten is dropped. <sum> is the
 * sum of the bytes before "END", modulo 65536, as four lowercase hexadecimal digits. A value is 1 to VALUE_CHARS
 * printable ASCII characters without spaces, already formatted by the producer ("6.4", "-0.12", "1"); a value the
 * producer does not have is left out.
 *
 * VALUE_LIST is the one list of keys, each shown on a page of dash.c: tools/values_file.py reads it from this file
 * to write records.
 */
#ifndef VALUES_H
#define VALUES_H

#include "wince.h"

#define VALUES_SIZE 1024
#define VALUE_CHARS 11

/* Status of a signal in definitions.yaml, shown next to its label. */
#define STATUS_OK 0
#define STATUS_UNVERIFIED 1
#define STATUS_UNSEEN 2

/* X(id, key, label, unit, status): keys are names of definitions.yaml; the value shown under a key is the catalogue
 * measure the NAS associates with it (src/dcipher/viewer/livekeys.py), whose first source may be another signal of
 * the same quantity (battery: battery_bcm first) or the signal converted (power in hp, rail in bar); units are the
 * measure's; the link_* values
 * come from the producer, not from the car. */
#define VALUE_LIST(X)                                                                                              \
    X(FUEL_L100, "fuel_l100", L"Consumption", L"L/100km", STATUS_OK)                                                   \
    X(BOOST_REL_BAR, "boost_rel_bar", L"Boost", L"bar", STATUS_OK)                                                     \
    X(BOOST_SP, "boost_sp_rel_bar", L"Boost target", L"bar", STATUS_OK)                                                \
    X(POWER, "power_kw", L"Power", L"hp", STATUS_OK)                                                                   \
    X(TORQUE, "torque_can", L"Torque", L"Nm", STATUS_OK)                                                               \
    X(FUEL_LH, "fuel_inj_lh", L"Fuel flow", L"L/h", STATUS_OK)                                                         \
    X(COOLANT, "coolant_can", L"Coolant", L"°C", STATUS_OK)                                                            \
    X(SPEED, "speed_can", L"Speed", L"km/h", STATUS_OK)                                                                \
    X(INTAKE_TEMP, "intake_temp", L"Intake air", L"°C", STATUS_OK)                                                     \
    X(RAIL, "rail_kpa", L"Rail", L"bar", STATUS_OK)                                                                    \
    X(BATTERY, "battery", L"Battery", L"V", STATUS_OK)                                                                 \
    X(SOOT, "soot_g", L"DPF soot", L"g", STATUS_UNVERIFIED)                                                            \
    X(REGEN_OK, "regen_ok", L"Regenerations", L"", STATUS_UNVERIFIED)                                                  \
    X(DPF_WARNING, "dpf_warning", L"DPF", L"1=clogged", STATUS_UNSEEN)                                                 \
    X(TRIP_KM, "trip_km", L"Distance", L"km", STATUS_OK)                                                               \
    X(TRIP_L100, "trip_l100", L"Avg consumption", L"L/100km", STATUS_OK)                                               \
    X(TRIP_AVG_SPEED, "trip_avg_speed", L"Average speed", L"km/h", STATUS_OK)                                          \
    X(TRIP_FUEL, "trip_fuel_l", L"Trip fuel", L"L", STATUS_OK)                                                         \
    X(FUEL_LEVEL, "fuel_level_l", L"Fuel in tank", L"L", STATUS_UNVERIFIED)                                            \
    X(OIL_DRAIN, "oil_drain_km", L"Oil change in", L"km", STATUS_OK)                                                   \
    X(LAT_G, "lat_g", L"Lateral", L"g", STATUS_OK)                                                                     \
    X(LONG_G, "long_g", L"Longitudinal", L"g", STATUS_OK)                                                              \
    X(YAW_RATE, "yaw_rate", L"Yaw rate", L"°/s", STATUS_OK)                                                            \
    X(BRAKE_PRESSURE, "brake_pressure", L"Brake", L"raw", STATUS_OK)                                                   \
    X(STEERING, "steering_angle", L"Steering", L"°", STATUS_OK)                                                        \
    X(LINK_FPS, "link_fps", L"CAN frames", L"/s", STATUS_OK)                                                           \
    X(LINK_AGE, "link_age_ms", L"Producer data age", L"ms", STATUS_OK)                                                 \
    X(LINK_DROPS, "link_drops", L"Radio packets lost", L"", STATUS_OK)

#define VALUE_ID(id, key, label, unit, status) V_##id,
enum { VALUE_LIST(VALUE_ID) VALUE_COUNT };
#undef VALUE_ID

/* Outcome of values_parse. */
enum {
    VALUES_OK,
    VALUES_SHORT,      /* fewer than VALUES_SIZE bytes */
    VALUES_BAD_HEADER, /* no "DCV1 <seq>" line */
    VALUES_BAD_LINE,   /* a line that is not "<key> <value>" */
    VALUES_TORN,       /* no END line, or its sequence differs from the header's */
    VALUES_BAD_SUM,
};

typedef struct {
    unsigned long seq;
    /* NUL-terminated values; an empty string for a value the record leaves out. */
    char text[VALUE_COUNT][VALUE_CHARS + 1];
} Values;

/* Reads a record of `size` bytes into `out`; on any outcome other than VALUES_OK, `out` is left as it was. */
int values_parse(const char *record, unsigned size, Values *out);

/* Name of an outcome, for the log. */
const char *values_outcome(int outcome);

extern const char *const value_keys[VALUE_COUNT];
extern const LPCWSTR value_labels[VALUE_COUNT];
extern const LPCWSTR value_units[VALUE_COUNT];
extern const unsigned char value_status[VALUE_COUNT];

#endif
