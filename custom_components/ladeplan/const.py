"""Konstanter for Ladeplan."""
from __future__ import annotations

DOMAIN = "ladeplan"
VERSION = "0.1.0"

PANEL_URL = "ladeplan"
STATIC_URL = "/ladeplan_static"
SIGNAL_UPDATE = "ladeplan_update"

STORAGE_KEY = "ladeplan.state"
STORAGE_VERSION = 1

# Konfiguration (config flow / options)
CONF_PRICE_ENTITIES = "price_entities"
CONF_FORECAST_ENTITY = "forecast_entity"
CONF_CHARGER_SWITCH = "charger_switch"
CONF_PLUGGED_SENSOR = "plugged_sensor"
CONF_ENERGY_SENSOR = "energy_sensor"
CONF_CAPACITY = "capacity"
CONF_POWER = "power"
CONF_EFFICIENCY = "efficiency"
CONF_NOTIFY = "notify_service"

DEFAULT_CAPACITY = 58.0
DEFAULT_POWER = 11.0
DEFAULT_EFFICIENCY = 90.0

# Tilstande
MODE_SMART = "smart"
MODE_NOW = "lad_nu"
MODE_OFF = "fra"
MODES = [MODE_SMART, MODE_NOW, MODE_OFF]
MODE_LABELS = {MODE_SMART: "Smart", MODE_NOW: "Lad nu", MODE_OFF: "Fra"}

# Status
ST_UNPLUGGED = "ikke_tilsluttet"
ST_CHARGING = "lader"
ST_PLANNED = "planlagt"
ST_WAITING = "venter_paa_priser"
ST_FULL = "fuld"
ST_OFF = "fra"
ST_NOW = "lad_nu"
ST_CANNOT = "kan_ikke_naa"
STATUS_LABELS = {
    ST_UNPLUGGED: "Ikke tilsluttet",
    ST_CHARGING: "Lader",
    ST_PLANNED: "Planlagt",
    ST_WAITING: "Venter på priser",
    ST_FULL: "Når målet",
    ST_OFF: "Slået fra",
    ST_NOW: "Lader nu (uden plan)",
    ST_CANNOT: "Kan ikke nå målet – lader alt hvad den kan",
}

# Kommandoer til laderen gentages højst så ofte (Monta poller ca. hvert 2. min)
COMMAND_COOLDOWN_S = 180
