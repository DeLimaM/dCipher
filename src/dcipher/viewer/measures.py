"""Le catalogue : une grandeur = une mesure, ses sources, son unité, sa couleur ; et les panneaux qui les montrent."""

from __future__ import annotations

from typing import Any

# Cheval-vapeur métrique (735,5 W), celui de la fiche du moteur : 66 kW = 90. Le hp anglo-saxon (745,7 W) donnerait 88.
KW_TO_METRIC_HP = 1.35962


RATE_SIGNAL = "fuel_rate_cps"


COUNTER_ML_PER_COUNT = 0.081  # 66A, calé sur les tics de trip_fuel_l (signaux.md)


COUNTER_LH_PER_CPS = COUNTER_ML_PER_COUNT * 3.6


RATE_LABEL = {"name": RATE_SIGNAL, "label": "Fuel counter rate", "unit": "counts/s", "source": "computed"}


# Une grandeur physique = une mesure, une unité, une couleur (son type). Les sources sont essayées dans l'ordre : la
# première présente dans la session donne la valeur. Tout le reste (témoins, doublons) ne se voit qu'en diagnostic.
MEASURES: tuple[dict[str, Any], ...] = (
    {
        "id": "speed",
        "title": "Speed",
        "type": "speed",
        "unit": "km/h",
        "digits": 0,
        "sources": [{"s": "speed"}, {"s": "speed_can"}],
    },
    {
        "id": "rpm",
        "title": "Engine speed",
        "type": "rpm",
        "unit": "rpm",
        "digits": 0,
        "sources": [{"s": "rpm"}, {"s": "rpm_can"}],
    },
    {"id": "pedal", "title": "Pedal", "type": "pedal", "unit": "%", "digits": 0, "sources": [{"s": "pedal_pct"}]},
    {"id": "load", "title": "Load", "type": "pedal", "unit": "%", "digits": 0, "sources": [{"s": "load"}]},
    {
        "id": "brake",
        "title": "Brake pressure",
        "short": "Brake",
        "type": "other",
        "unit": "raw",
        "digits": 0,
        "sources": [{"s": "brake_pressure"}],
    },
    {
        "id": "lat_g",
        "title": "Lateral acceleration",
        "short": "Lateral",
        "type": "acceleration",
        "unit": "g",
        "digits": 2,
        "sources": [{"s": "lat_g"}],
    },
    {
        "id": "long_g",
        "title": "Longitudinal acceleration",
        "short": "Longitudinal",
        "type": "acceleration",
        "unit": "g",
        "digits": 2,
        "sources": [{"s": "long_g"}],
    },
    {
        "id": "torque",
        "title": "Torque",
        "type": "torque",
        "unit": "Nm",
        "digits": 0,
        "sources": [{"s": "torque_nm"}, {"s": "torque_can"}],
    },
    {
        "id": "power",
        "title": "Power",
        "type": "torque",
        "unit": "hp",
        "digits": 0,
        "sources": [{"s": "power_kw", "k": KW_TO_METRIC_HP}],
    },
    {
        "id": "boost",
        "title": "Boost pressure",
        "short": "Boost",
        "type": "pressure",
        "unit": "bar",
        "digits": 2,
        "sources": [{"s": "boost_rel_bar"}, {"s": "boost_kpa", "k": 0.01}],
    },
    {
        "id": "boost_sp",
        "title": "Boost target",
        "short": "Target",
        "type": "pressure",
        "unit": "bar",
        "digits": 2,
        "sources": [{"s": "boost_sp_rel_bar"}],
    },
    {
        "id": "rail",
        "title": "Rail pressure",
        "short": "Rail",
        "type": "pressure",
        "unit": "bar",
        "digits": 0,
        "sources": [{"s": "rail_kpa", "k": 0.01}],
    },
    {
        "id": "baro",
        "title": "Barometric pressure",
        "type": "pressure",
        "unit": "bar",
        "digits": 2,
        "sources": [{"s": "baro_kpa", "k": 0.01}],
    },
    {
        "id": "fuel_lh",
        "title": "Fuel flow",
        "short": "Fuel flow",
        "type": "fuel",
        "unit": "L/h",
        "digits": 1,
        "sources": [{"s": "fuel_inj_lh"}, {"s": RATE_SIGNAL, "k": COUNTER_LH_PER_CPS}, {"s": "fuel_rate"}],
    },
    {
        "id": "fuel_l100",
        "title": "Instant consumption",
        "short": "Consumption",
        "type": "fuel",
        "unit": "L/100 km",
        "digits": 1,
        "sources": [{"s": "fuel_inj_l100"}, {"s": "fuel_l100"}],
    },
    {
        "id": "fuel_qty",
        "title": "Injected fuel",
        "type": "fuel",
        "unit": "mg/stroke",
        "digits": 1,
        "sources": [{"s": "fuel_qty_mg"}],
    },
    {
        "id": "coolant",
        "title": "Coolant",
        "type": "temperature",
        "unit": "°C",
        "digits": 0,
        "warn": 105,
        "crit": 115,
        "sources": [{"s": "coolant"}, {"s": "coolant_can"}],
    },
    {
        "id": "intake",
        "title": "Intake air",
        "type": "temperature",
        "unit": "°C",
        "digits": 0,
        "sources": [{"s": "intake_temp"}],
    },
    {
        "id": "ambient",
        "title": "Ambient",
        "type": "temperature",
        "unit": "°C",
        "digits": 0,
        "sources": [{"s": "ambient_temp"}, {"s": "ambient_can"}],
    },
    {"id": "maf", "title": "Air flow", "type": "other", "unit": "g/s", "digits": 1, "sources": [{"s": "maf"}]},
    {"id": "odometer", "title": "Odometer", "type": "other", "unit": "km", "digits": 1, "sources": [{"s": "odometer"}]},
    {
        "id": "battery",
        "title": "Battery",
        "type": "other",
        "unit": "V",
        "digits": 1,
        "low": 11.8,
        "sources": [{"s": "battery"}],
    },
    {"id": "soot", "title": "DPF soot", "type": "other", "unit": "g", "digits": 2, "sources": [{"s": "soot_g"}]},
    {
        "id": "eco",
        "title": "Mode",
        "type": "other",
        "unit": "",
        "digits": 0,
        "state": True,
        "sources": [{"s": "eco_mode"}],
    },
)


MEASURE_BY_ID = {m["id"]: m for m in MEASURES}


def _panel(panel: dict[str, Any]) -> dict[str, Any]:
    first = MEASURE_BY_ID[panel["series"][0]["m"]]
    return {**panel, "unit": first["unit"], "type": first["type"]}


# Un panneau = une seule unité, un seul type de mesure donc une seule couleur, et au plus 4 courbes.
PANELS: tuple[dict[str, Any], ...] = tuple(
    _panel(p)
    for p in (
        {"id": "speed", "title": "Speed", "series": [{"m": "speed"}]},
        {"id": "rpm", "title": "Engine speed", "series": [{"m": "rpm"}]},
        {"id": "pedal", "title": "Pedal and load", "series": [{"m": "pedal"}, {"m": "load"}]},
        {"id": "brake", "title": "Brake pressure", "series": [{"m": "brake"}]},
        {
            "id": "acceleration",
            "title": "Acceleration",
            "series": [{"m": "lat_g", "n": "Lateral"}, {"m": "long_g", "n": "Longitudinal"}],
        },
        {"id": "torque", "title": "Torque", "series": [{"m": "torque"}]},
        {"id": "power", "title": "Power", "series": [{"m": "power"}]},
        {
            "id": "boost",
            "title": "Boost pressure",
            "series": [{"m": "boost", "n": "Measured"}, {"m": "boost_sp", "n": "Target"}],
        },
        {"id": "rail", "title": "Rail pressure", "series": [{"m": "rail"}]},
        {"id": "fuel_flow", "title": "Fuel flow", "series": [{"m": "fuel_lh"}]},
        {"id": "consumption", "title": "Instant consumption", "ymax": 40, "series": [{"m": "fuel_l100"}]},
        {"id": "fuel_qty", "title": "Injected fuel", "series": [{"m": "fuel_qty"}]},
        {
            "id": "temperatures",
            "title": "Temperatures",
            "series": [{"m": "coolant"}, {"m": "intake"}, {"m": "ambient"}],
        },
        {"id": "air", "title": "Air flow", "series": [{"m": "maf"}]},
        {"id": "battery", "title": "Battery", "series": [{"m": "battery"}]},
        {"id": "soot", "title": "DPF soot", "series": [{"m": "soot"}]},
        {"id": "eco", "title": "Mode", "step": True, "states": {"1": "Eco", "2": "Normal"}, "series": [{"m": "eco"}]},
    )
)


COCKPIT = ("speed", "rpm", "pedal", "boost", "torque", "power")  # la vidéo n'en garde que les 4 premiers


TILES = (
    "speed",
    "rpm",
    "pedal",
    "brake",
    "lat_g",
    "torque",
    "power",
    "boost",
    "rail",
    "coolant",
    "battery",
    "fuel_lh",
    "fuel_l100",
    "soot",
    "odometer",
)


# Signaux enregistrés mais visibles seulement en diagnostic : doublons, témoins, valeurs constantes ou réfutées.
DIAGNOSTIC_ONLY = frozenset(
    {
        "boost_mbar",
        "boost_sp_hpa",
        "brake_switch",
        "fuel_counter",
        "fuel_level",
        "map_kpa",
        "map_max_kpa",
        "map_mbar",
        "oil_pid",
        "oil_temp",
        "pedal",
        "regen_ok",
        "rpm_ddt",
        "trip_fuel_l",
        "trip_km",
        "trip_l100",
        "vehicle_minutes",
        "yaw_rate",
    }
)


def source_of(measure: dict[str, Any], series: dict[str, tuple[list[float], list[float]]]) -> dict[str, Any] | None:
    """La source qui donne la valeur de cette mesure dans cette session : la première présente."""
    return next((src for src in measure["sources"] if src["s"] in series and series[src["s"]][0]), None)
