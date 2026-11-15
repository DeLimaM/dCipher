"""Le catalogue : une grandeur = une mesure, ses sources, son unité, sa couleur, son échelle."""

from __future__ import annotations

from typing import Any

# Cheval-vapeur métrique (735,5 W), celui de la fiche du moteur : 66 kW = 90. Le hp anglo-saxon (745,7 W) donnerait 88.
KW_TO_METRIC_HP = 1.35962


RATE_SIGNAL = "fuel_rate_cps"


COUNTER_ML_PER_COUNT = 0.081  # 66A, calé sur les tics de trip_fuel_l


COUNTER_LH_PER_CPS = COUNTER_ML_PER_COUNT * 3.6


RATE_LABEL = {"name": RATE_SIGNAL, "label": "Fuel counter rate", "unit": "counts/s", "source": "computed"}


# Une grandeur physique = une mesure, une unité, une couleur (son type). Les sources sont essayées dans l'ordre : la
# première présente dans la session donne la valeur. Tout le reste (témoins, doublons) ne se voit qu'en diagnostic.
# `range` : échelle des courbes, élargie aux valeurs du trajet sauf si `clip` (consommation instantanée : pics à
# l'arrêt) ; absente, l'échelle suit les valeurs. `cap` : plafond appliqué après le facteur de la source.
MEASURES: tuple[dict[str, Any], ...] = (
    {
        "id": "speed",
        "title": "Speed",
        "type": "speed",
        "unit": "km/h",
        "digits": 0,
        "range": (0, 100),
        "sources": [{"s": "speed"}, {"s": "speed_can"}],
    },
    {
        "id": "rpm",
        "title": "Engine speed",
        "type": "rpm",
        "unit": "rpm",
        "digits": 0,
        "range": (0, 3500),
        "sources": [{"s": "rpm"}, {"s": "rpm_can"}],
    },
    {
        "id": "power",
        "title": "Power (estimated)",
        "short": "Power",
        "type": "power",
        "unit": "hp",
        "digits": 0,
        "range": (-20, 90),
        "sources": [{"s": "power_kw", "k": KW_TO_METRIC_HP}],
    },
    {
        "id": "torque",
        "title": "Torque",
        "type": "power",
        "unit": "Nm",
        "digits": 0,
        "range": (-50, 220),
        "sources": [{"s": "torque_nm"}, {"s": "torque_can"}],
    },
    {
        "id": "pedal",
        "title": "Accelerator pedal",
        "short": "Accelerator",
        "type": "pedal",
        "unit": "%",
        "digits": 0,
        "range": (0, 100),
        "sources": [{"s": "pedal_pct"}],
    },
    {
        "id": "load",
        "title": "Engine load",
        "short": "Load",
        "type": "pedal",
        "unit": "%",
        "digits": 0,
        "range": (0, 100),
        "sources": [{"s": "load"}],
    },
    # Pression de freinage brute ramenée en % par ÷ 2, plafonnée à 100 ; le titre signale l'échelle provisoire.
    {
        "id": "brake",
        "title": "Brake pedal (scale assumed)",
        "short": "Brake",
        "type": "pedal",
        "unit": "%",
        "digits": 0,
        "range": (0, 100),
        "cap": 100,
        "sources": [{"s": "brake_pressure", "k": 0.5}],
    },
    {
        "id": "boost",
        "title": "Boost pressure",
        "short": "Boost",
        "type": "pressure",
        "unit": "bar",
        "digits": 2,
        "range": (-0.2, 1.6),
        "sources": [{"s": "boost_rel_bar"}, {"s": "boost_kpa", "k": 0.01}],
    },
    {
        "id": "boost_sp",
        "title": "Boost target",
        "short": "Target",
        "type": "pressure",
        "unit": "bar",
        "digits": 2,
        "range": (-0.2, 1.6),
        "sources": [{"s": "boost_sp_rel_bar"}],
    },
    {
        "id": "rail",
        "title": "Rail pressure",
        "short": "Rail",
        "type": "pressure",
        "unit": "bar",
        "digits": 0,
        "range": (0, 1600),
        "sources": [{"s": "rail_kpa", "k": 0.01}],
    },
    {
        "id": "baro",
        "title": "Barometric pressure",
        "short": "Baro",
        "type": "pressure",
        "unit": "bar",
        "digits": 2,
        "sources": [{"s": "baro_kpa", "k": 0.01}],
    },
    {
        "id": "maf",
        "title": "Air flow",
        "type": "neutral",
        "unit": "g/s",
        "digits": 1,
        "range": (0, 90),
        "sources": [{"s": "maf"}],
    },
    {
        "id": "fuel_lh",
        "title": "Fuel flow",
        "type": "fuel",
        "unit": "L/h",
        "digits": 1,
        "range": (0, 20),
        "sources": [{"s": "fuel_inj_lh"}, {"s": RATE_SIGNAL, "k": COUNTER_LH_PER_CPS}, {"s": "fuel_rate"}],
    },
    {
        "id": "fuel_l100",
        "title": "Instant consumption",
        "short": "Consumption",
        "type": "fuel",
        "unit": "L/100 km",
        "digits": 1,
        "range": (0, 20),
        "clip": True,
        "sources": [{"s": "fuel_inj_l100"}, {"s": "fuel_l100"}],
    },
    {
        "id": "fuel_qty",
        "title": "Injected quantity",
        "short": "Injected",
        "type": "fuel",
        "unit": "mg/stroke",
        "digits": 1,
        "range": (0, 45),
        "sources": [{"s": "fuel_qty_mg"}],
    },
    {
        "id": "coolant",
        "title": "Coolant temperature",
        "short": "Coolant",
        "type": "temperature",
        "unit": "°C",
        "digits": 0,
        "range": (0, 110),
        "warn": 105,
        "crit": 115,
        "sources": [{"s": "coolant"}, {"s": "coolant_can"}],
    },
    {
        "id": "intake",
        "title": "Intake air temperature",
        "short": "Intake air",
        "type": "temperature",
        "unit": "°C",
        "digits": 0,
        "range": (0, 50),
        "sources": [{"s": "intake_temp"}],
    },
    {
        "id": "ambient",
        "title": "Ambient temperature",
        "short": "Ambient",
        "type": "temperature",
        "unit": "°C",
        "digits": 0,
        "sources": [{"s": "ambient_temp"}, {"s": "ambient_can"}],
    },
    {
        "id": "battery",
        "title": "Battery voltage",
        "short": "Battery",
        "type": "neutral",
        "unit": "V",
        "digits": 1,
        "range": (11, 15.5),
        "low": 11.8,
        "sources": [{"s": "battery"}],
    },
    {
        "id": "odometer",
        "title": "Odometer",
        "type": "neutral",
        "unit": "km",
        "digits": 1,
        "sources": [{"s": "odometer"}],
    },
    {"id": "soot", "title": "DPF soot", "type": "neutral", "unit": "g", "digits": 2, "sources": [{"s": "soot_g"}]},
    {
        "id": "lat_g",
        "title": "Lateral acceleration",
        "short": "Lateral",
        "type": "neutral",
        "unit": "g",
        "digits": 2,
        "range": (-0.7, 0.7),
        "sources": [{"s": "lat_g"}],
    },
    {
        "id": "long_g",
        "title": "Longitudinal acceleration",
        "short": "Longitudinal",
        "type": "neutral",
        "unit": "g",
        "digits": 2,
        "range": (-0.4, 0.4),
        "sources": [{"s": "long_g"}],
    },
    {
        "id": "eco",
        "title": "Eco mode",
        "short": "Mode",
        "type": "neutral",
        "unit": "",
        "digits": 0,
        "state": True,
        "sources": [{"s": "eco_mode"}],
    },
)


MEASURE_BY_ID = {m["id"]: m for m in MEASURES}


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


def scaled(measure: dict[str, Any], source: dict[str, Any], value: float) -> float:
    """Valeur brute de la source ramenée dans l'unité de la mesure : facteur, puis plafond éventuel."""
    value *= source.get("k", 1.0)
    cap = measure.get("cap")
    return min(value, cap) if cap is not None else value
