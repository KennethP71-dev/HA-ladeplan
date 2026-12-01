"""Konstanter for Ladeplan."""
from __future__ import annotations

DOMAIN = "ladeplan"
VERSION = "0.10.3"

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
CONF_SOC_SENSOR = "soc_sensor"
CONF_LIMIT_SENSOR = "limit_sensor"
CONF_POWER_SENSORS = "power_sensors"
CONF_NET_ENTITY = "net_entity"  # nettarif pr. kvarter (fx Strømlignings distribution)

# Tarifmodel 3.0 – tidsbåndene er de samme hos de fleste netselskaber
LOAD_BANDS = [(0, 6, "lav"), (6, 17, "høj"), (17, 21, "spids"), (21, 24, "høj")]
LOAD_LABELS = {"lav": "Lavlast (00–06)", "høj": "Højlast (06–17, 21–24)", "spids": "Spidslast (17–21)"}
WINTER_MONTHS = (10, 11, 12, 1, 2, 3)  # vintertarif oktober–marts, sommertarif april–september
# N1's nettarif for private (C-kunder) inkl. moms, kr/kWh. Kilde: N1's pressemeddelelse om vintertariffer
# (vinter okt. 2026–mar. 2027, sommer apr.–sep. 2026). Bruges kun, når Strømligning ikke har tariffen for dagen.
N1_TARIFF = {
    "winter": {"lav": 0.11, "høj": 0.33, "spids": 0.99},
    "summer": {"lav": 0.11, "høj": 0.16, "spids": 0.43},
}

# Ekstra lader, der kun vises (fx en lader uden åbent API)
CONF_VIEW_NAME = "view_name"
CONF_VIEW_POWER = "view_power_sensors"
CONF_VIEW_ENERGY = "view_energy_sensor"

# Så længe ventes på svar om, hvilken bil der er sat i, før standardbilen vælges
CHOOSE_CAR_MINUTES = 10
NOTIFY_ACTION_PREFIX = "LADEPLAN_CAR_"

# En fase regnes som aktiv over denne effekt (W)
PHASE_ACTIVE_W = 300
# Panelet opdateres højst så ofte ved ændringer i effekt (sekunder)
LIVE_THROTTLE_S = 5

# Bilens batteri-sensor regnes for frisk så længe efter sidste opdatering
SOC_FRESH_HOURS = 6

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
ST_NORULE = "ingen_regel"
STATUS_LABELS = {
    ST_UNPLUGGED: "Ikke tilsluttet",
    ST_CHARGING: "Lader",
    ST_PLANNED: "Planlagt",
    ST_WAITING: "Venter på priser",
    ST_FULL: "Når målet",
    ST_OFF: "Slået fra",
    ST_NOW: "Lader nu (uden plan)",
    ST_CANNOT: "Kan ikke nå målet – lader alt hvad den kan",
    ST_NORULE: "Ingen dage er slået til",
}

# Ugedage (nøgler i reglerne, mandag = 0)
DAYS = ["man", "tir", "ons", "tor", "fre", "lor", "son"]

# Kommandoer til laderen gentages højst så ofte (Monta poller ca. hvert 2. min)
COMMAND_COOLDOWN_S = 180
# Efter en afvisning fra laderen ventes så længe, før der prøves automatisk igen
FAIL_COOLDOWN_S = 600
# Så længe ventes på, at laderen bekræfter en kommando
CONFIRM_TIMEOUT_S = 330  # Monta giver selv op efter 5 min uden bil
