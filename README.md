# Ladeplan

Smart-ladning af husstandens elbiler på én lader i Home Assistant – med eget panel i sidebaren.

- **Flere biler:** hver bil har navn, batteri, ladeeffekt, batteri-sensor og sin egen ugeplan. Når kablet sættes i, spørger Ladeplan (i panelet og som besked på telefonen), hvilken bil det er. Svarer ingen inden 10 minutter, bruges standardbilen.
- **Statistik pr. bil:** hver opladning registreres med kWh, pris pr. kvarter, kr/kWh, maks. kW og faser, batteri før/efter og sparet beløb. Totaler for denne og sidste uge/måned med udvikling, kørte km og pris pr. 100 km (med en km-tæller-sensor), månedssøjler og CSV-eksport. Biler kan holdes ude af statistikken.
- **Genkendelse via Monta:** bruger Monta-laderen, ved Ladeplan hvordan ladningen blev godkendt (bil-id via AutoCharge, RFID-brik eller appen). Vælger man bilen én gang, huskes bil-id'et, og næste gang vælges bilen automatisk. Klient-ID og hemmelighed hentes fra Monta-integrationen.
- **Ekstra lader til visning:** en lader, der ikke kan styres (fx Clever), kan vises med effekt, faser og dagens kWh.
- **Tre tilstande:** Smart (følger reglerne), Lad nu, Fra.
- **Ugeplan:** én regel pr. ugedag med "klar kl." og mål i % – eller ingen ladning den dag.
- **Kun næste ladning:** overstyrer reglen én gang (fx 100 % kl. 06 før en tur) og slår sig selv fra bagefter.
- **Batteri nu:** hentes fra en valgfri batteri-sensor i bilen (fx VW EU Data Act). Uden sensor, eller når den er forældet, angives det med en skyder, når bilen sættes i. Under ladning anslås niveauet ud fra en energimåler.
- **Ladehastighed:** viser aktuel effekt i kW og antal aktive faser, når der lades (valgfri effekt-sensorer pr. fase).
- **Bilens ladegrænse:** vises i panelet med en advarsel, hvis målet er højere.
- **Billigste perioder:** vælger de billigste 15-minutters perioder frem til deadline. Mangler morgendagens priser, venter planen, til de kommer (medmindre tiden ellers bliver for kort).
- Styrer laderen via en almindelig switch (fx Monta *Start/Stop* fra `hass-monta`).

## Installation
1. HACS → Integrationer → ⋮ → Brugerdefinerede repositories → tilføj dette repo (type Integration).
2. Download **Ladeplan** og genstart Home Assistant.
3. Indstillinger → Enheder og tjenester → Tilføj integration → **Ladeplan**.

Opsætningen foreslår selv Strømligning-priser og Monta-entiteter, hvis de findes.

| Felt | Eksempel |
|---|---|
| Elpriser | `sensor.stromligning_current_price_vat`, `binary_sensor.stromligning_tomorrow_available_vat` |
| Prisprognose | `sensor.stromligning_forecasts_vat` |
| Laderens start/stop | `switch.<lader>_start_stop` |
| Kabel tilsluttet | `binary_sensor.<lader>_cable_plugged_in` |
| Energimåler | En kWh-total for laderen (fx en Shelly 3EM) |
| Effekt pr. fase | Tre effekt-sensorer for L1, L2, L3 – eller én samlet |
| Bilens batteri-sensor | Batteriniveau i % fra bilen |
| Bilens ladegrænse | Ladegrænse i % fra bilen |

Prissensorer skal have attributten `prices` med `start`, `end`, `price` (Strømligning) eller `raw_today`/`raw_tomorrow` (Energi Data Service).

## Vigtigt
Slå laderens egen smart-ladning/planlægning fra i leverandørens app, ellers kan de to systemer modarbejde hinanden.

## Entiteter
| Entitet | Indhold |
|---|---|
| `select.ladeplan_tilstand` | Smart / Lad nu / Fra |
| `select.ladeplan_bil_ved_laderen` | Hvilken bil står ved laderen |
| `sensor.ladeplan_status` | Status med plan i attributterne |
| `sensor.ladeplan_batteri_anslaet` | Anslået batteriniveau |
| `sensor.ladeplan_naeste_start` | Start på næste ladeperiode |
| `sensor.ladeplan_klar_kl` | Næste deadline |
| `sensor.ladeplan_forventet_pris` | Forventet pris for planen |
| `sensor.ladeplan_ladeeffekt` | Aktuel effekt i kW, faser i attributterne |
| `binary_sensor.ladeplan_ladevindue` | Tændt, mens planen siger lad |

## Websocket
`ladeplan/state`, `ladeplan/subscribe`, `ladeplan/update` (bruges af panelet).
