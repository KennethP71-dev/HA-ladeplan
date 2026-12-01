// Ladeplan – panel til Home Assistant. Ren web component uden afhængigheder.

const MODES = [
  { key: "smart", label: "Smart", icon: "mdi:auto-fix" },
  { key: "lad_nu", label: "Lad nu", icon: "mdi:lightning-bolt" },
  { key: "fra", label: "Fra", icon: "mdi:pause" },
];
const DAYS = [
  ["man", "Mandag"], ["tir", "Tirsdag"], ["ons", "Onsdag"], ["tor", "Torsdag"],
  ["fre", "Fredag"], ["lor", "Lørdag"], ["son", "Søndag"],
];
const SOURCE_LABEL = { engang: "Kun næste ladning", ...Object.fromEntries(DAYS.map(([k, n]) => [k, n])) };
const TARGETS = [30, 40, 50, 60, 70, 75, 80, 85, 90, 95, 100];
const PANEL_VERSION = "0.10.3";

const fmtTime = (iso) =>
  new Date(iso).toLocaleTimeString("da-DK", { hour: "2-digit", minute: "2-digit" });
const fmtDay = (iso) => {
  const d = new Date(iso);
  const now = new Date();
  const tom = new Date(now); tom.setDate(now.getDate() + 1);
  if (d.toDateString() === now.toDateString()) return "i dag";
  if (d.toDateString() === tom.toDateString()) return "i morgen";
  return d.toLocaleDateString("da-DK", { weekday: "long" });
};
const kr = (v) => `${Math.round(v)} kr`;
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

class LadeplanPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._data = null;
    this._unsub = null;
    this._busy = false;
    this._draftSoc = null;
    this._pending = false;
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    if (first) this._connect();
    if (this._menu) { this._menu.hass = hass; }
  }
  set narrow(v) { this._narrow = v; if (this._menu) this._menu.narrow = v; }
  set panel(_p) {}

  async _connect() {
    try {
      this._unsub = await this._hass.connection.subscribeMessage(
        (msg) => {
          // Ny bil ved laderen: vis den
          if (this._data && msg.active_car !== this._data.active_car) { this._view = null; this._draftSoc = null; }
          this._data = msg; this._render();
        },
        { type: "ladeplan/subscribe" }
      );
    } catch (e) {
      this._error = e.message || String(e);
      this._render();
    }
  }

  disconnectedCallback() {
    if (this._unsub) { this._unsub(); this._unsub = null; }
  }
  connectedCallback() {
    if (this._hass && !this._unsub) this._connect();
  }

  async _send(payload) {
    if (this._data && ("soc" in payload || "rules" in payload || "once" in payload) && !payload.car) {
      payload = { ...payload, car: this._viewCar(this._data).id };
    }
    try {
      this._data = await this._hass.callWS({ type: "ladeplan/update", ...payload });
    } catch (e) {
      this._toast(e.message || "Kunne ikke gemme");
    }
    this._pending = false;
    this._render(true);
  }

  _toast(message) {
    this.dispatchEvent(new CustomEvent("hass-notification", { detail: { message }, bubbles: true, composed: true }));
  }

  // Undgå at tegne om, mens brugeren trækker i en skyder eller skriver i et felt
  _interacting() {
    const a = this.shadowRoot.activeElement;
    return this._busy || !!this._carEdit || !!this._confirm || (a && (a.tagName === "INPUT" || a.tagName === "SELECT"));
  }

  _render(force = false) {
    if (!force && this._interacting()) { this._pending = true; return; }
    const root = this.shadowRoot;
    if (this._error) { root.innerHTML = `${STYLE}<div class="wrap"><div class="card">${esc(this._error)}</div></div>`; return; }
    const d = this._data;
    if (!d) { root.innerHTML = `${STYLE}${this._toolbar()}<div class="wrap"><div class="card muted">Henter ladeplan…</div></div>`; this._wireMenu(); return; }

    root.innerHTML = `${STYLE}${this._toolbar()}<div class="wrap">
      ${this._chooseCard(d)}
      ${this._carChips(d)}
      ${this._hero(d)}
      ${this._atCharger(d) ? `${this._modes(d)}${this._commandCard(d)}${this._planCard(d)}` : this._notAtCharger(d)}
      ${this._priceCard(d)}
      ${this._onceCard(d)}
      ${this._rulesCard(d)}
      ${this._statsCard(d)}
      ${this._viewCard(d)}
      ${d.version && d.version !== PANEL_VERSION ? `<div class="note">Panelet er en ældre version (${PANEL_VERSION}) end integrationen (${esc(d.version)}). Genindlæs siden med Ctrl+F5 – på telefonen: luk og åbn appen.</div>` : ""}
      <div class="foot"><a href="/config/integrations/integration/ladeplan">Indstillinger for ladere og priser</a> · version ${PANEL_VERSION}</div>
    </div>${this._confirmSheet(d)}${this._carSheet(d)}`;
    this._wireMenu();
    this._wire();
    this._wirePrices();
    clearTimeout(this._hideTimer);
    if (d.command) this._hideTimer = setTimeout(() => this._render(), 30000);
  }

  _toolbar() {
    return `<div class="toolbar"><span id="menu"></span><div class="title">Ladeplan</div></div>`;
  }
  _wireMenu() {
    const holder = this.shadowRoot.getElementById("menu");
    if (!holder) return;
    if (!this._menu) this._menu = document.createElement("ha-menu-button");
    this._menu.hass = this._hass;
    this._menu.narrow = this._narrow;
    holder.appendChild(this._menu);
  }

  // Bilen der vises: valgt i chip-rækken, ellers bilen ved laderen
  _viewCar(d) {
    return d.cars.find((c) => c.id === this._view) || d.cars.find((c) => c.id === d.active_car) || d.cars[0];
  }
  _atCharger(d) { return this._viewCar(d).id === d.active_car; }

  _chooseCard(d) {
    if (!d.plugged || d.car_confirmed || d.cars.length < 2) return "";
    const def = d.cars.find((c) => c.id === d.active_car);
    const mins = d.choose_until ? Math.max(0, Math.ceil((new Date(d.choose_until) - Date.now()) / 60000)) : null;
    return `<div class="card choose">
      <div class="h"><ha-icon icon="mdi:power-plug"></ha-icon> En bil er sat i</div>
      <div class="muted">Hvilken bil lader?</div>
      <div class="choose-btns">${d.cars.map((c) =>
        `<button data-choose="${c.id}" class="${c.id === d.active_car ? "primary" : ""}">${esc(c.name)}</button>`).join("")}</div>
      ${this._montaLine(d)}
      ${mins != null ? `<div class="muted small">${esc(def ? def.name : "")} vælges automatisk om ${mins} min</div>` : ""}
    </div>`;
  }

  _montaLine(d) {
    const m = d.monta || {};
    if (!m.enabled) return "";
    if (m.identifying) return `<div class="mline"><ha-icon icon="mdi:loading" class="spin"></ha-icon>Spørger Monta, hvilken bil det er…</div>`;
    const l = m.last;
    if (!l) return `<div class="mline muted"><ha-icon icon="mdi:help-circle-outline"></ha-icon>Monta har ikke oprettet en ladning endnu (fx venter på swipe).</div>`;
    const how = l.type === "vehicleId" ? `bil-id ${esc(l.id || l.vehicle_id || "")}`
      : l.type === "rfid" ? `RFID-brik ${esc(l.id || "")}` : l.type === "app" ? "Monta-appen" : esc(l.type || "ukendt");
    const known = l.key ? d.cars.find((c) => (c.auth_keys || []).includes(l.key)) : null;
    return `<div class="mline"><ha-icon icon="mdi:card-account-details-outline"></ha-icon><span>Monta: godkendt via ${how}${
      l.key && !known ? " – vælg bilen, så huskes den til næste gang" : l.type === "app" ? " – bilen kan ikke genkendes" : ""}</span></div>`;
  }

  _carChips(d) {
    const vc = this._viewCar(d);
    return `<div class="chips">${d.cars.map((c) => `
      <button class="chip ${c.id === vc.id ? "sel" : ""}" data-view="${c.id}">
        ${c.id === d.active_car && d.plugged ? `<span class="dot" title="Ved laderen"></span>` : ""}${esc(c.name)}</button>`).join("")}
      <button class="chip add" id="add-car" aria-label="Tilføj bil"><ha-icon icon="mdi:plus"></ha-icon></button>
    </div>`;
  }

  _notAtCharger(d) {
    const vc = this._viewCar(d);
    const ac = d.cars.find((c) => c.id === d.active_car);
    return `<div class="card">
      <div class="h">${esc(vc.name)} er ikke ved laderen</div>
      <div class="muted">Planen følger ${d.plugged ? "bilen ved laderen" : "den sidst tilsluttede bil"}: ${esc(ac ? ac.name : "")}. Her kan du rette ${esc(vc.name)}s batteri og ugeplan.</div>
      ${d.plugged ? `<button id="make-active" data-car="${vc.id}">Det er ${esc(vc.name)}, der står ved laderen</button>` : ""}
    </div>`;
  }

  // ---------- elpriser ----------
  _ensurePrices(d) {
    if (this._pricesLoading || (this._prices && this._prices.rev === d.price_rev && this._prices.day === new Date().toDateString())) return;
    this._pricesLoading = true;
    this._hass.callWS({ type: "ladeplan/prices" }).then((res) => {
      this._prices = { ...res, rev: d.price_rev, day: new Date().toDateString() };
    }).catch(() => { this._prices = { days: [], rev: d.price_rev, day: new Date().toDateString() }; })
      .finally(() => { this._pricesLoading = false; this._render(); });
  }

  _priceDay(d) {
    const days = (this._prices && this._prices.days) || [];
    const want = this._priceTab ?? 0;
    return { days, day: days[want] && days[want].slots.length ? days[want] : days[0], idx: days[want] && days[want].slots.length ? want : 0 };
  }

  _priceCard(d) {
    this._ensurePrices(d);
    const { days, day, idx } = this._priceDay(d);
    if (!day || !day.slots.length) return "";
    const slots = day.slots;
    const vals = slots.map((s) => s[1]);
    const max = Math.max(...vals);
    const minI = vals.indexOf(Math.min(...vals)), maxI = vals.indexOf(max);
    const mean = vals.reduce((a, b) => a + b, 0) / vals.length;
    // Billig/dyr i forhold til dagens gennemsnit (±10 %) – vurderet pr. time, så en time har én farve
    const level = (p) => (p < mean * 0.9 ? "cheap" : p > mean * 1.1 ? "dear" : "mid");
    const hourAvg = {};
    slots.forEach((s) => { const k = s[0].slice(0, 13); (hourAvg[k] = hourAvg[k] || []).push(s[1]); });
    const levelAt = (i) => { const a = hourAvg[slots[i][0].slice(0, 13)]; return level(a.reduce((x, y) => x + y, 0) / a.length); };
    const kr = (v) => v.toLocaleString("da-DK", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    const segs = (d.plan && d.mode === "smart" ? d.plan.segments : []).map(([a, b]) => [new Date(a).getTime(), new Date(b).getTime()]);
    const now = Date.now();
    const charging = (iso) => { const t = new Date(iso).getTime(); return segs.some(([a, b]) => t + 7.5 * 60e3 > a && t < b); };
    const curI = slots.findIndex((s) => { const t = new Date(s[0]).getTime(); return t <= now && now < t + 15 * 60e3; });
    this._priceMeta = { slots, level, levelAt, kr, charging };
    const sel = this._priceSel != null && this._priceSel < slots.length ? this._priceSel : curI >= 0 ? curI : minI;
    const tomorrowOk = days[1] && days[1].slots.length;
    // Rækker pr. time med fire kvarter-streger
    const hours = [];
    slots.forEach((s, i) => {
      const h = new Date(s[0]).getHours();
      if (!hours.length || hours[hours.length - 1].h !== h) hours.push({ h, items: [] });
      hours[hours.length - 1].items.push(i);
    });
    const rows = hours.map(({ h, items }) => {
      const avg = items.reduce((a, i) => a + slots[i][1], 0) / items.length;
      const isNow = items.includes(curI);
      return `<div class="prow ${isNow ? "now" : ""}">
        <span class="ph-l">${String(h).padStart(2, "0")}</span>
        <div class="pbars">${items.map((i) => {
          const [iso, p, net, fc] = slots[i];
          const w = Math.max(2, p / max * 100);
          const nw = net != null ? Math.min(w, net / max * 100) : 0;
          const past = new Date(iso).getTime() + 15 * 60e3 <= now;
          return `<div class="pq ${levelAt(i)} ${past ? "past" : ""} ${fc ? "fc" : ""} ${i === sel ? "sel" : ""}" data-pi="${i}">
            ${charging(iso) ? `<i class="pchg"></i>` : ""}<span class="pfill" style="width:${w}%"><span class="pnet" style="width:${w ? nw / w * 100 : 0}%"></span></span></div>`;
        }).join("")}</div>
        <span class="ph-r">${kr(avg)}</span>
      </div>`;
    }).join("");
    return `<div class="card prices">
      <div class="row between"><div class="h">Elpriser</div><div class="muted small">kr/kWh inkl. moms</div></div>
      <div class="ptabs">${days.map((x, i) => `<button data-ptab="${i}" class="${i === idx ? "sel" : ""}" ${x.slots.length ? "" : "disabled"}>${x.label}${!x.slots.length ? " (ca. kl. 13)" : ""}</button>`).join("")}</div>
      <div class="pstats">
        <div><b>${kr(vals[minI])} kr</b><span class="muted small">kl. ${fmtTime(slots[minI][0])} <span class="cheap-t">▼</span></span></div>
        <div><b>${kr(mean)} kr</b><span class="muted small">gennemsnit</span></div>
        <div><b>${kr(max)} kr</b><span class="muted small">kl. ${fmtTime(slots[maxI][0])} <span class="dear-t">▲</span></span></div>
      </div>
      <div class="pread" id="pread">${this._priceReadout(sel)}</div>
      <div class="pchart" id="pchart">${rows}</div>
      <div class="legend"><span><i class="sw cheap"></i>Billig</span><span><i class="sw mid"></i>Middel</span><span><i class="sw dear"></i>Dyr</span>
        <span><i class="sw netc"></i>Nettarif</span>${segs.length ? `<span><i class="sw chg"></i>Ladning</span>` : ""}</div>
      <div class="muted small">Tryk på grafen – eller hold fingeren nede og træk – for at se prisen.</div>
      ${day.sources && day.sources.length ? `<div class="muted small">Kilde: ${day.sources.map(esc).join(", ")}${day.slots.length < 48 ? " · timepriser" : " · kvarterpriser"}</div>` : ""}
    </div>`;
  }

  _priceReadout(i) {
    const m = this._priceMeta;
    if (!m || !m.slots[i]) return "";
    const [iso, p, net, fc, band] = m.slots[i];
    const bandTxt = band && this._prices && this._prices.bands ? this._prices.bands[band] : null;
    const end = new Date(new Date(iso).getTime() + 15 * 60e3).toISOString();
    const names = { cheap: "Billig", mid: "Middel", dear: "Dyr" };
    return `<span class="pr-time">Kl. ${fmtTime(iso)}–${fmtTime(end)}</span>
      <span class="pr-price ${m.levelAt(i)}-t">${m.kr(p)} kr</span>
      <span class="muted small">${names[m.levelAt(i)]}${net != null ? ` · nettarif ${m.kr(net)} kr` : ""}${bandTxt ? ` (${bandTxt})` : ""}${fc ? " · prognose" : ""}${m.charging(iso) ? " · ⚡ planlagt ladning" : ""}</span>`;
  }

  _wirePrices() {
    const chart = this.shadowRoot.getElementById("pchart");
    if (!chart) return;
    const pick = (x, y) => {
      const el = this.shadowRoot.elementFromPoint ? this.shadowRoot.elementFromPoint(x, y) : null;
      const q = el && el.closest ? el.closest("[data-pi]") : null;
      if (!q) return;
      const i = Number(q.dataset.pi);
      if (i === this._priceSel) return;
      this._priceSel = i;
      chart.querySelectorAll(".pq.sel").forEach((n) => n.classList.remove("sel"));
      q.classList.add("sel");
      const r = this.shadowRoot.getElementById("pread");
      if (r) r.innerHTML = this._priceReadout(i);
    };
    // Mus/pen: klik og træk. Touch: tryk vælger; hold 250 ms og træk for at scrubbe uden at rulle siden.
    chart.addEventListener("pointerdown", (e) => {
      pick(e.clientX, e.clientY);
      if (e.pointerType !== "touch") { this._busy = true; chart.setPointerCapture(e.pointerId); }
    });
    chart.addEventListener("pointermove", (e) => { if (this._busy && e.pointerType !== "touch") pick(e.clientX, e.clientY); });
    const endMouse = () => { if (this._busy) { this._busy = false; } };
    chart.addEventListener("pointerup", endMouse);
    chart.addEventListener("pointercancel", endMouse);
    let hold = null, scrubbing = false;
    chart.addEventListener("touchstart", (e) => {
      const t = e.touches[0];
      hold = setTimeout(() => { scrubbing = true; this._busy = true; pick(t.clientX, t.clientY); chart.classList.add("scrub"); }, 250);
    }, { passive: true });
    chart.addEventListener("touchmove", (e) => {
      if (scrubbing) { e.preventDefault(); const t = e.touches[0]; pick(t.clientX, t.clientY); }
      else { clearTimeout(hold); }
    }, { passive: false });
    const endTouch = () => { clearTimeout(hold); if (scrubbing) { scrubbing = false; this._busy = false; chart.classList.remove("scrub"); } };
    chart.addEventListener("touchend", endTouch);
    chart.addEventListener("touchcancel", endTouch);
    this.shadowRoot.querySelectorAll("[data-ptab]").forEach((b) => b.addEventListener("click", () => {
      this._priceTab = Number(b.dataset.ptab); this._priceSel = null; this._render(true);
    }));
  }

  // ---------- statistik ----------
  _ensureHistory(d) {
    const vc = this._viewCar(d);
    if (!vc.stats) return;
    const h = this._hist;
    if (this._histLoading || (h && h.car === vc.id && h.rev === d.history_rev)) return;
    this._histLoading = true;
    this._hass.callWS({ type: "ladeplan/history", car: vc.id }).then((res) => {
      this._hist = { car: vc.id, rev: d.history_rev, data: res };
    }).catch(() => {
      this._hist = { car: vc.id, rev: d.history_rev, data: null, error: true };
    }).finally(() => { this._histLoading = false; this._render(); });
  }

  _statsCard(d) {
    const vc = this._viewCar(d);
    if (!vc.stats) return "";
    this._ensureHistory(d);
    const h = this._hist && this._hist.car === vc.id ? this._hist.data : null;
    if (!h && this._hist && this._hist.car === vc.id && this._hist.error) {
      return `<div class="card"><div class="h">Statistik for ${esc(vc.name)}</div><div class="muted">Kunne ikke hente statistikken.</div></div>`;
    }
    if (!h) return `<div class="card"><div class="h">Statistik for ${esc(vc.name)}</div><div class="muted">Henter…</div></div>`;
    const per = this._period || "month";
    const p = h.stats.periods[per];
    const kr = (v, dec = 0) => v == null ? "–" : `${v.toLocaleString("da-DK", { minimumFractionDigits: dec, maximumFractionDigits: dec })} kr`;
    const num = (v, dec = 1) => v == null ? "–" : v.toLocaleString("da-DK", { minimumFractionDigits: dec, maximumFractionDigits: dec });
    const arrow = (pct, goodWhenDown = true) => {
      if (pct == null) return `<span class="tr muted">ingen sammenligning</span>`;
      if (pct === 0) return `<span class="tr muted">= ${p.vs}</span>`;
      const up = pct > 0;
      const cls = (up === goodWhenDown) ? "bad" : "good";
      return `<span class="tr ${cls}">${up ? "▲" : "▼"} ${Math.abs(pct)} % mod ${p.vs}</span>`;
    };
    const avgTrend = p.trend.avg == null ? `<span class="tr muted">ingen sammenligning</span>`
      : `<span class="tr ${p.trend.avg > 0 ? "bad" : "good"}">${p.trend.avg > 0 ? "▲" : "▼"} ${num(Math.abs(p.trend.avg), 2)} kr mod ${p.vs}</span>`;
    const cur = h.current || (d.session && d.session.car === vc.id ? d.session : null);
    const tabs = [["week", "Denne uge"], ["last_week", "Sidste uge"], ["month", "Denne md."], ["last_month", "Sidste md."]];
    return `<div class="card stats">
      <div class="row between"><div class="h">Statistik for ${esc(vc.name)}</div>
        <button class="link" id="csv">Hent CSV</button></div>
      ${cur ? `<div class="cur"><ha-icon icon="mdi:ev-plug-type2"></ha-icon>Opladning i gang: ${num(cur.kwh, 1)} kWh · ${kr(cur.cost, 2)}</div>` : ""}
      <div class="tabs">${tabs.map(([k, n]) => `<button class="${k === per ? "sel" : ""}" data-period="${k}">${n}</button>`).join("")}</div>
      <div class="kpis">
        <div class="kpi"><div class="kl">Ladet</div><div class="kv">${num(p.kwh)} kWh</div>${arrow(p.trend.kwh)}</div>
        <div class="kpi"><div class="kl">Pris i alt</div><div class="kv">${kr(p.cost)}</div>${arrow(p.trend.cost)}</div>
        <div class="kpi"><div class="kl">Gns. pris</div><div class="kv">${p.avg == null ? "–" : `${num(p.avg, 2)} kr/kWh`}</div>${avgTrend}</div>
        <div class="kpi"><div class="kl">Kørt</div><div class="kv">${p.km == null ? "–" : `${num(p.km, 0)} km`}</div>
          <span class="tr muted">${p.count} ${p.count === 1 ? "opladning" : "opladninger"}</span></div>
      </div>
      ${p.kwh_100 != null ? `<div class="row between"><span class="muted">Pr. 100 km (hjemmeladning)</span><b>${num(p.kwh_100)} kWh · ${kr(p.kr_100)}</b></div>` : ""}
      ${!h.has_odometer ? `<div class="muted small">Vælg en km-tæller under bilens indstillinger for at se kørte km og pris pr. km.</div>` : ""}
      ${p.away_hint ? `<div class="note">Bilen har kørt mere, end hjemmeladningen dækker – der er sikkert ladet ude. Pr. 100 km er derfor for lavt.</div>` : ""}
      ${p.saved > 0 ? `<div class="row between"><span class="muted">Sparet ved smart ladning</span><b class="good">${kr(p.saved)}</b></div>` : ""}
      ${this._monthBars(h)}
      ${this._sessionList(d, h)}
    </div>`;
  }

  _monthBars(h) {
    const m = h.stats.monthly;
    const max = Math.max(1, ...m.map((x) => x.cost));
    const names = ["jan", "feb", "mar", "apr", "maj", "jun", "jul", "aug", "sep", "okt", "nov", "dec"];
    if (!m.some((x) => x.kwh > 0)) return "";
    return `<div class="mb-head row between"><span class="h2">Pr. måned</span><span class="muted small">kr</span></div>
      <div class="mbars">${m.map((x, i) => {
        const mi = Number(x.month.slice(5, 7)) - 1;
        return `<div class="mbar" title="${names[mi]} ${x.month.slice(0, 4)}: ${Math.round(x.cost)} kr · ${x.kwh} kWh">
          <div class="mfill ${i === m.length - 1 ? "now" : ""}" style="height:${Math.max(2, x.cost / max * 100)}%"></div>
          <span>${names[mi][0]}</span></div>`;
      }).join("")}</div>`;
  }

  _sessionList(d, h) {
    const all = h.sessions;
    if (!all.length) return `<div class="muted small">Ingen afsluttede opladninger endnu. De registreres automatisk, når kablet tages ud.</div>`;
    const list = this._showAll ? all : all.slice(0, 5);
    const day = (iso) => new Date(iso).toLocaleDateString("da-DK", { weekday: "short", day: "numeric", month: "short" });
    const f = (v, dec) => v == null ? "–" : v.toLocaleString("da-DK", { minimumFractionDigits: dec, maximumFractionDigits: dec });
    return `<div class="h2">Opladninger</div>
      ${list.map((s) => {
        const open = this._openSession === s.id;
        const avg = s.kwh ? s.cost / s.kwh : null;
        return `<div class="ses ${open ? "open" : ""}">
          <button class="ses-head" data-ses="${s.id}">
            <span><b>${day(s.start)}</b> · ${fmtTime(s.start)}–${s.end ? fmtTime(s.end) : ""}</span><b>${f(s.cost, 0)} kr</b>
            <span class="muted small">${f(s.kwh, 1)} kWh · ${f(avg, 2)} kr/kWh${s.peak_kw ? ` · ${f(s.peak_kw, 1)} kW` : ""}${s.phases ? ` · ${s.phases} faser` : ""}</span>
            <span class="pill ${s.mode === "Lad nu" ? "warn" : ""}">${esc(s.mode || "")}</span>
          </button>
          ${open ? this._sessionDetail(d, s) : ""}
        </div>`;
      }).join("")}
      ${all.length > 5 ? `<button class="link" id="show-all">${this._showAll ? "Vis færre" : `Vis alle ${all.length}`}</button>` : ""}`;
  }

  _sessionDetail(d, s) {
    const slots = s.slots || [];
    const f = (v, dec) => v == null ? "–" : v.toLocaleString("da-DK", { minimumFractionDigits: dec, maximumFractionDigits: dec });
    let chart = "";
    if (slots.length) {
      const W = 320, H = 70, bw = W / slots.length;
      const maxKw = Math.max(1, ...slots.map((x) => x[1] * 4));
      const prices = slots.map((x) => x[2]);
      const pmax = Math.max(...prices), pmin = Math.min(...prices);
      const py = (p) => 6 + (1 - (p - pmin) / ((pmax - pmin) || 1)) * (H - 20);
      chart = `<svg viewBox="0 0 ${W} ${H + 12}" class="chart" role="img" aria-label="Effekt og pris under opladningen">
        ${slots.map((x, i) => `<rect class="bar on" x="${(i * bw + 0.5).toFixed(1)}" y="${(H - x[1] * 4 / maxKw * (H - 8)).toFixed(1)}" width="${Math.max(1, bw - 1).toFixed(1)}" height="${(x[1] * 4 / maxKw * (H - 8)).toFixed(1)}" rx="1"><title>${fmtTime(x[0])}: ${f(x[1] * 4, 1)} kW · ${f(x[2], 2)} kr/kWh</title></rect>`).join("")}
        <polyline class="pline" fill="none" points="${slots.map((x, i) => `${(i * bw + bw / 2).toFixed(1)},${py(x[2]).toFixed(1)}`).join(" ")}"/>
        <text x="0" y="${H + 11}" class="lbl">${fmtTime(slots[0][0])}</text><text x="${W}" y="${H + 11}" class="lbl" text-anchor="end">${fmtTime(slots[slots.length - 1][0])}</text>
      </svg><div class="legend"><span><i class="sw on"></i>kW</span><span><i class="sw line"></i>pris ${f(pmin, 2)}–${f(pmax, 2)} kr/kWh</span></div>`;
    }
    const others = d.cars.filter((c) => c.id !== s.car);
    return `<div class="ses-detail">
      ${chart}
      <div class="row between"><span class="muted">Batteri</span><span>${s.soc_start != null ? Math.round(s.soc_start) : "–"} % → ${s.soc_end != null ? Math.round(s.soc_end) : "–"} %</span></div>
      ${s.saved != null ? `<div class="row between"><span class="muted">Sparet mod at lade med det samme</span><span class="${s.saved > 0 ? "good" : ""}">${f(s.saved, 2)} kr</span></div>` : ""}
      <div class="row between gap">
        ${others.length ? `<select data-move="${s.id}" aria-label="Flyt til anden bil"><option value="">Flyt til bil…</option>${others.map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join("")}</select>` : "<span></span>"}
        <button class="link danger-text" data-del="${s.id}">${this._confirmDel === s.id ? "Tryk igen for at slette" : "Slet"}</button>
      </div>
    </div>`;
  }

  _viewCard(d) {
    const v = d.view;
    if (!v) return "";
    const l = v.live;
    const fmt = (x) => x.toLocaleString("da-DK", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
    const charging = l && l.charging;
    const phases = l && l.active_phases ? ` · ${l.active_phases} ${l.active_phases === 1 ? "fase" : "faser"}` : "";
    return `<div class="card">
      <div class="row between"><div class="h">${esc(v.name)}</div><div class="chip">Kun visning</div></div>
      <div class="row between">
        <div class="lv ${charging ? "" : "off"}"><ha-icon icon="${charging ? "mdi:flash" : "mdi:flash-off"}"></ha-icon>${l ? fmt(l.kw) : "–"} <span class="unit">kW</span></div>
        <div class="muted small">${charging ? `lader nu${phases}` : "lader ikke"}</div>
      </div>
      ${charging && l.phases.length ? l.phases.map((p) => {
        const kw = p.kw || 0; const max = Math.max(3.7, ...l.phases.map((q) => q.kw || 0));
        return `<div class="ph ${kw * 1000 >= 300 ? "on" : ""}"><span>${p.name}</span><div class="pbar"><div style="width:${Math.min(100, kw / max * 100)}%"></div></div><span class="pkw">${fmt(kw)} kW</span></div>`;
      }).join("") : ""}
      ${v.today_kwh != null ? `<div class="muted small">I dag: ${fmt(v.today_kwh)} kWh</div>` : ""}
    </div>`;
  }

  _carSheet(d) {
    const s = this._carEdit;
    if (!s) return "";
    const c = s.id ? d.cars.find((x) => x.id === s.id) : null;
    if (s.id && !c) return "";
    const sensors = Object.keys(this._hass.states).filter((e) => e.startsWith("sensor.") || e.startsWith("number."))
      .filter((e) => (this._hass.states[e].attributes.unit_of_measurement || "") === "%");
    const isDefault = c && c.id === d.default_car;
    const kms = Object.keys(this._hass.states).filter((e) => e.startsWith("sensor.") && (this._hass.states[e].attributes.unit_of_measurement || "") === "km");
    const dr = s.draft || {};
    const v = (k, fallback) => esc(dr[k] ?? fallback ?? "");
    return `<div class="scrim" id="car-scrim"></div>
      <div class="sheet" role="dialog" aria-modal="true" aria-labelledby="car-title">
        <div class="sheet-title" id="car-title">${c ? `Indstillinger for ${esc(c.name)}` : "Tilføj bil"}</div>
        <label>Navn<input id="cs-name" data-draft="name" type="text" maxlength="30" value="${v("name", c ? c.name : "")}" placeholder="Fx ID.7"></label>
        <label>Batteri (kWh)<input id="cs-cap" data-draft="cap" type="number" min="5" max="200" step="0.5" value="${v("cap", c ? c.capacity : 58)}"></label>
        <label>Ladeeffekt (kW)<input id="cs-pow" data-draft="pow" type="number" min="1" max="22" step="0.1" value="${v("pow", c ? c.power : 11)}"></label>
        ${c ? `<label>Batteri-sensor<input id="cs-soc" data-draft="soc" list="pct" type="text" value="${v("soc", c.soc_sensor)}" placeholder="valgfri"></label>
        <label>Ladegrænse-sensor<input id="cs-lim" data-draft="lim" list="pct" type="text" value="${v("lim", c.limit_sensor)}" placeholder="valgfri"></label>
        <datalist id="pct">${sensors.map((e) => `<option value="${e}">`).join("")}</datalist>
        <label>Km-tæller<input id="cs-odo" data-draft="odo" list="kmlist" type="text" value="${v("odo", c.odometer_sensor)}" placeholder="valgfri"></label>
        <datalist id="kmlist">${kms.map((e) => `<option value="${e}">`).join("")}</datalist>
        <label>Med i statistik<ha-switch id="cs-stats" ${(dr.stats ?? c.stats) ? "checked" : ""}></ha-switch></label>
        ${(c.auth_keys || []).length ? `<div class="h2">Genkendes af Monta via</div>${c.auth_keys.map((k) => `
          <div class="row between"><span class="small">${k.startsWith("vehicleId:") ? "Bil-id" : "RFID-brik"} ${esc(k.split(":").slice(1).join(":"))}</span>
          <button class="link danger-text" data-forget="${esc(k)}">Glem</button></div>`).join("")}` : ""}
        <label>Standardbil<ha-switch id="cs-default" ${isDefault ? "checked disabled" : dr.def ? "checked" : ""}></ha-switch></label>
        <div class="muted small">Standardbilen vælges, når ingen svarer på, hvilken bil der er sat i.</div>` : ""}
        <div class="sheet-actions">
          <button id="cs-cancel">Annuller</button>
          <button id="cs-save" class="primary">${c ? "Gem" : "Tilføj"}</button>
        </div>
        ${c && d.cars.length > 1 ? `<button id="cs-delete" class="link danger-text">${s.confirmDelete ? `Tryk igen for at slette ${esc(c.name)}` : "Slet bil"}</button>` : ""}
      </div>`;
  }

  // Hvor kommer batteriniveauet fra, og hvor gammelt er det
  _socSource(c) {
    if (!c.soc_set_at) return { icon: "mdi:help-circle-outline", text: "Batteriniveauet er ikke angivet endnu", stale: true };
    const at = new Date(c.soc_set_at);
    const hours = (Date.now() - at) / 3600e3;
    const when = `${fmtDay(c.soc_set_at)} kl. ${fmtTime(c.soc_set_at)}`;
    const age = hours < 1 ? `${Math.max(1, Math.round(hours * 60))} min siden`
      : hours < 48 ? `${Math.round(hours)} timer siden` : `${Math.round(hours / 24)} dage siden`;
    const grown = c.soc_base != null && Math.round(c.soc) > Math.round(c.soc_base);
    const base = c.soc_base != null ? Math.round(c.soc_base) : null;
    if (c.soc_source === "monta") {
      return grown
        ? { icon: "mdi:calculator-variant-outline", text: `Anslået: ${base} % fra Monta + ladet siden`, sub: `Aflæst ${when} (${age})` }
        : { icon: "mdi:ev-station", text: "Aflæst fra Monta-laderen", sub: `${when} (${age})`, stale: hours > 6 };
    }
    if (c.soc_source === "bil") {
      const via = c.soc_source_name ? ` via ${esc(c.soc_source_name)}` : "";
      return grown
        ? { icon: "mdi:calculator-variant-outline", text: `Anslået: ${base} % aflæst fra bilen${via} + ladet siden`,
            sub: `Aflæst ${when} (${age})` }
        : { icon: "mdi:car-connected", text: `Aflæst automatisk fra bilen${via}`,
            sub: `Senest opdateret ${when} (${age})`, stale: hours > 6 };
    }
    return grown
      ? { icon: "mdi:calculator-variant-outline", text: `Anslået: ${base} % angivet manuelt + ladet siden`, sub: `Angivet ${when} (${age})` }
      : { icon: "mdi:gesture-tap", text: "Angivet manuelt med skyderen", sub: `${when} (${age})`, stale: hours > 24 };
  }

  _hero(d) {
    const c = this._viewCar(d);
    const here = this._atCharger(d);
    const soc = this._draftSoc ?? Math.round(c.soc);
    const target = here && d.plan ? d.plan.target : 80;
    const tone = here && (d.status === "lader" || d.status === "lad_nu") ? "on" : here && d.plugged ? "idle" : "off";
    const ask = here && d.plugged && d.needs_soc && d.car_confirmed;
    const src = this._socSource(c);
    const limit = c.car_limit != null ? Math.round(c.car_limit) : null;
    const statusText = here ? d.status_label : "Ikke ved laderen";
    return `<div class="card hero ${ask ? "ask" : ""}">
      <div class="row between">
        <div>
          <div class="big">${soc}<span class="unit">%</span></div>
          <div class="status ${tone}"><ha-icon icon="${here && d.plugged ? "mdi:power-plug" : "mdi:power-plug-off"}"></ha-icon>${esc(statusText)}</div>
        </div>
        <button class="icon-btn" id="car-settings" aria-label="Indstillinger for ${esc(c.name)}"><ha-icon icon="mdi:cog-outline"></ha-icon></button>
      </div>
      <div class="muted small">${esc(c.name)} · ${c.capacity} kWh · ${c.power} kW</div>
      ${here && d.plugged && d.monta && d.monta.recognized && (c.auth_keys || []).includes(d.monta.recognized)
        ? `<div class="mline good"><ha-icon icon="mdi:check-decagram"></ha-icon>Genkendt automatisk af Monta</div>` : ""}
      <div class="battery"><div class="fill ${tone}" style="width:${soc}%"></div><div class="target" style="left:${target}%" title="Mål ${target} %"></div></div>
      ${here ? this._live(d) : ""}
      ${ask ? `<div class="ask-text">${esc(c.name)} er sat i. Hvor meget strøm er der på?</div>` : ""}
      <div class="row gap">
        <input id="soc" type="range" min="0" max="100" step="1" value="${soc}" aria-label="Batteri nu">
        <button id="soc-save" class="${ask ? "primary" : ""}">${ask ? "Gem" : c.soc_source === "bil" ? "Overstyr" : "Ret"}</button>
      </div>
      <div class="src ${src.stale ? "stale" : ""}"><ha-icon icon="${src.icon}"></ha-icon><div>
        <div>${src.text}</div>${src.sub ? `<div class="muted small">${src.sub}</div>` : ""}
      </div></div>
      ${limit != null ? `<div class="muted small">Bilens ladegrænse: ${limit} %</div>` : ""}
      ${limit != null && target > limit ? `<div class="note">Målet (${target} %) er højere end bilens ladegrænse (${limit} %). Bilen stopper ved ${limit} %.</div>` : ""}
    </div>`;
  }

  _live(d) {
    const l = d.live;
    if (!l || !l.charging) return "";
    const fmt = (v) => v.toLocaleString("da-DK", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
    const phaseTxt = l.active_phases ? ` · ${l.active_phases} ${l.active_phases === 1 ? "fase" : "faser"}` : "";
    const maxKw = Math.max(3.7, ...l.phases.map((p) => p.kw || 0));
    const bars = l.phases.map((p) => {
      const kw = p.kw || 0;
      const on = kw * 1000 >= 300;
      return `<div class="ph ${on ? "on" : ""}">
        <span>${p.name}</span>
        <div class="pbar"><div style="width:${Math.min(100, (kw / maxKw) * 100)}%"></div></div>
        <span class="pkw">${p.kw == null ? "–" : fmt(kw)} kW</span></div>`;
    }).join("");
    return `<div class="live">
      <div class="row between"><div class="lv"><ha-icon icon="mdi:flash"></ha-icon>${fmt(l.kw)} <span class="unit">kW</span></div>
        <div class="muted small">lader nu${phaseTxt}</div></div>
      ${bars}
    </div>`;
  }

  _confirmText(d, mode) {
    const charging = d.charger_on || (d.live && d.live.charging);
    const seg = d.plan && d.plan.segments && d.plan.segments[0];
    if (mode === "lad_nu") {
      return {
        title: "Start ladning nu?",
        body: "Ladeplan sender en start til laderen med det samme. Den lader uden at se på prisen, til bilen er fuld eller kablet tages ud."
          + (d.plugged ? "" : " Laderen melder ikke bilen endnu, men starten sendes alligevel – det svarer til at swipe i Monta-appen. Sæt kablet i inden for 5 minutter."),
        ok: "Start ladning", icon: "mdi:lightning-bolt",
      };
    }
    if (mode === "fra") {
      return {
        title: "Slå ladning fra?",
        body: (charging ? "Ladningen stoppes nu. " : "") + "Der lades ikke, før du vælger Smart eller Lad nu igen.",
        ok: charging ? "Stop ladning" : "Slå fra", icon: "mdi:pause", danger: true,
      };
    }
    return {
      title: "Følg ladeplanen?",
      body: charging && seg && new Date(seg[0]) > new Date()
        ? `Ladningen stoppes nu og fortsætter i de billige timer fra kl. ${fmtTime(seg[0])}.`
        : "Laderen styres igen efter ugeplanen og elprisen.",
      ok: "Følg planen", icon: "mdi:auto-fix",
    };
  }

  _confirmSheet(d) {
    if (!this._confirm) return "";
    const t = this._confirmText(d, this._confirm);
    return `<div class="scrim" id="scrim"></div>
      <div class="sheet" role="dialog" aria-modal="true" aria-labelledby="sheet-title">
        <ha-icon class="sheet-icon ${t.danger ? "danger" : ""}" icon="${t.icon}"></ha-icon>
        <div class="sheet-title" id="sheet-title">${t.title}</div>
        <div class="muted">${t.body}</div>
        <div class="sheet-actions">
          <button id="confirm-cancel">Annuller</button>
          <button id="confirm-ok" class="primary ${t.danger ? "danger" : ""}">${t.ok}</button>
        </div>
      </div>`;
  }

  _commandCard(d) {
    const c = d.command;
    if (!c) return "";
    const age = (Date.now() - new Date(c.updated).getTime()) / 1000;
    if (c.phase === "confirmed" && age > 120) return "";
    if ((c.phase === "failed" || c.phase === "timeout") && age > 1800) return "";
    if (c.phase === "cancelled") {
      if (age > 90) return "";
      return `<div class="card cmd cancelled">
        <div class="row between"><div class="h">Ladningen blev ikke startet</div><div class="muted small">${fmtTime(c.updated)}</div></div>
        <div class="step"><ha-icon icon="mdi:information-outline"></ha-icon><span>${esc(c.error || "")}</span></div>
      </div>`;
    }
    if (!c.by_user && c.phase === "confirmed") return "";
    const start = c.action === "start";
    const labels = start
      ? ["Sender start til laderen", "Monta har modtaget – venter på bilen", "Laderen lader"]
      : ["Sender stop til laderen", "Monta har modtaget", "Laderen er stoppet"];
    const order = { sending: 0, sent: 1, confirmed: 3, failed: 1, timeout: 2 };
    const reached = order[c.phase] ?? 0;
    const step = (i) => {
      let cls = "todo", icon = "mdi:circle-outline";
      if (i < reached) { cls = "done"; icon = "mdi:check-circle"; }
      else if (i === reached && c.phase === "failed") { cls = "bad"; icon = "mdi:close-circle"; }
      else if (i === reached && c.phase === "timeout") { cls = "warn"; icon = "mdi:alert-circle"; }
      else if (i === reached) { cls = "active"; icon = "mdi:loading"; }
      if (c.phase === "sending" && i === 0) { cls = "active"; icon = "mdi:loading"; }
      return `<div class="step ${cls}"><ha-icon icon="${icon}"></ha-icon><span>${labels[i]}</span></div>`;
    };
    const head = c.phase === "confirmed" ? (start ? "Ladningen er startet" : "Ladningen er stoppet")
      : c.phase === "failed" ? "Laderen afviste kommandoen"
      : c.phase === "timeout" ? (start ? "Ingen bil tilsluttet" : "Ingen bekræftelse fra laderen")
      : start ? "Starter ladning…" : "Stopper ladning…";
    const retry = c.phase === "failed" || (c.phase === "timeout" && !start);
    return `<div class="card cmd ${c.phase}">
      <div class="row between"><div class="h">${head}</div><div class="muted small">${fmtTime(c.at)}</div></div>
      ${[0, 1, 2].map(step).join("")}
      ${c.error ? `<div class="note">${esc(c.error)}</div>` : ""}
      ${retry ? `<button id="cmd-retry" class="primary">Prøv igen</button>` : ""}
    </div>`;
  }

  _modes(d) {
    return `<div class="seg">${MODES.map((m) => `
      <button class="${d.mode === m.key ? "sel" : ""}" data-mode="${m.key}">
        <ha-icon icon="${m.icon}"></ha-icon><span>${m.label}</span></button>`).join("")}</div>`;
  }

  _planCard(d) {
    const p = d.plan;
    if (!p) return "";
    let main, sub;
    if (d.mode === "fra") { main = "Slået fra"; sub = "Laderen lader ikke, før du vælger Smart eller Lad nu."; }
    else if (d.mode === "lad_nu") {
      main = "Lader med det samme";
      sub = d.manual_start
        ? `Startet i Monta-appen kl. ${fmtTime(d.manual_start)}. Skifter tilbage til Smart, når kablet tages ud.`
        : "Skifter tilbage til Smart, når kablet tages ud.";
    }
    else if (p.full) { main = `Når ${p.target} %`; sub = "Der skal ikke lades mere før næste deadline."; }
    else if (p.waiting) { main = "Venter på priser"; sub = "Planen lægges, når morgendagens priser kommer (ca. kl. 13)."; }
    else if (p.segments.length) {
      main = p.segments.map(([a, b]) => `${fmtTime(a)}–${fmtTime(b)}`).join(", ");
      sub = `${p.energy} kWh · ca. ${kr(p.cost)}${p.savings >= 1 ? ` · sparer ${kr(p.savings)}` : ""}`;
    } else { main = "Ingen ladning planlagt"; sub = ""; }

    const notes = [];
    if (p.preliminary && !p.waiting && d.mode === "smart") notes.push("Foreløbig – ikke alle priser er kendt endnu.");
    if (p.cannot_reach && d.mode === "smart") notes.push("Tiden er for kort til at nå målet. Der lades hele vejen.");

    return `<div class="card">
      <div class="row between"><div class="h">Næste ladning</div><div class="chip">${SOURCE_LABEL[p.source] || ""}</div></div>
      <div class="main">${main}</div>
      <div class="muted">${sub}</div>
      <div class="muted">Klar ${fmtDay(p.deadline)} kl. ${fmtTime(p.deadline)} med ${p.target} %</div>
      ${notes.map((n) => `<div class="note">${n}</div>`).join("")}
    </div>`;
  }

  _chart(d) {
    const prices = d.prices || [];
    if (!prices.length || !d.plan) return "";
    const now = new Date(d.now).getTime();
    const dl = new Date(d.plan.deadline).getTime();
    const list = prices.filter((x) => new Date(x.s).getTime() + 15 * 60e3 > now);
    if (!list.length) return "";
    const segs = (d.plan.segments || []).map(([a, b]) => [new Date(a).getTime(), new Date(b).getTime()]);
    const max = Math.max(...list.map((x) => x.p)), min = Math.min(...list.map((x) => x.p));
    const W = 340, H = 90, bw = W / list.length;
    const y = (p) => H - 10 - ((p - min * 0.9) / (max - min * 0.9 || 1)) * (H - 22);
    let bars = "", labels = "", lastHour = null;
    list.forEach((x, i) => {
      const t = new Date(x.s).getTime();
      const on = segs.some(([a, b]) => t + 7.5 * 60e3 > a && t < b);
      const after = t >= dl;
      const cls = on ? "bar on" : after ? "bar after" : x.f ? "bar fc" : "bar";
      bars += `<rect class="${cls}" x="${(i * bw + 0.5).toFixed(1)}" y="${y(x.p).toFixed(1)}" width="${Math.max(1, bw - 1).toFixed(1)}" height="${(H - 10 - y(x.p)).toFixed(1)}" rx="1"><title>${fmtTime(x.s)}: ${x.p.toFixed(2)} kr/kWh</title></rect>`;
      const h = new Date(x.s).getHours();
      if (new Date(x.s).getMinutes() === 0 && h % 3 === 0 && h !== lastHour) {
        labels += `<text x="${(i * bw).toFixed(1)}" y="${H + 2}" class="lbl">${String(h).padStart(2, "0")}</text>`;
        lastHour = h;
      }
    });
    const start = new Date(list[0].s).getTime();
    const span = list.length * 15 * 60e3;
    const xOf = (t) => ((t - start) / span) * W;
    const xd = xOf(dl);
    const flag = xd > 0 && xd <= W ? `<line x1="${xd}" x2="${xd}" y1="4" y2="${H - 10}" class="dl"/><text x="${Math.min(xd + 3, W - 26)}" y="12" class="lbl">klar</text>` : "";
    const xn = xOf(now);
    const nowLine = xn >= 0 ? `<line x1="${xn}" x2="${xn}" y1="4" y2="${H - 10}" class="nowl"/>` : "";
    return `<svg viewBox="0 -2 ${W} ${H + 8}" class="chart" role="img" aria-label="Elpriser frem til deadline">${bars}${nowLine}${flag}${labels}</svg>
      <div class="legend"><span><i class="sw on"></i>Lader</span><span><i class="sw"></i>Pris</span><span class="muted small">${min.toFixed(2)}–${max.toFixed(2)} kr/kWh</span></div>`;
  }

  _onceCard(d) {
    const o = this._viewCar(d).once;
    return `<div class="card">
      <div class="row between">
        <div><div class="h">Kun næste ladning</div><div class="muted small">Overstyrer reglen én gang og slår sig selv fra bagefter.</div></div>
        <ha-switch id="once-active" ${o.active ? "checked" : ""}></ha-switch>
      </div>
      ${o.active ? `<div class="rule">
        <label>Klar kl.<input id="once-time" type="time" value="${o.time}"></label>
        ${this._target("once-target", o.target)}
      </div>` : ""}
    </div>`;
  }

  _rulesCard(d) {
    const next = this._atCharger(d) && d.plan && d.plan.source !== "engang" ? d.plan.source : null;
    const rows = DAYS.map(([key, name]) => {
      const r = this._viewCar(d).rules[key];
      const on = r.active !== false;
      const opts = [...new Set([...TARGETS, r.target])].sort((a, b) => a - b)
        .map((t) => `<option value="${t}" ${t === r.target ? "selected" : ""}>${t} %</option>`).join("");
      return `<div class="day ${on ? "" : "off"} ${key === next ? "next" : ""}">
        <ha-switch data-day="${key}" ${on ? "checked" : ""} aria-label="${name}"></ha-switch>
        <span class="dn">${name}</span>
        ${on ? `<input data-rule="${key}" type="time" value="${r.time}" aria-label="${name} klar kl.">
          <select data-rule="${key}" aria-label="${name} mål">${opts}</select>`
          : `<span class="muted small free">Ingen ladning</span>`}
      </div>`;
    }).join("");
    return `<div class="card">
      <div class="h">Ugeplan${d.cars.length > 1 ? ` for ${esc(this._viewCar(d).name)}` : ""}</div>
      <div class="day head"><span></span><span></span><span>Klar kl.</span><span>Mål</span></div>
      ${rows}
      <button id="copy-mon" class="link">Kopiér mandag til tirsdag–fredag</button>
    </div>`;
  }

  _target(id, value, rule = "") {
    return `<label class="tgt">Mål <b id="${id}-out">${value} %</b>
      <input id="${id}" ${rule ? `data-rule="${rule}" data-field="target"` : ""} type="range" min="30" max="100" step="5" value="${value}"></label>`;
  }

  _wire() {
    const $ = (s) => this.shadowRoot.querySelector(s);
    const $$ = (s) => this.shadowRoot.querySelectorAll(s);

    // Skydere: hold igen med gentegning mens der trækkes
    $$('input[type="range"]').forEach((el) => {
      el.addEventListener("pointerdown", () => { this._busy = true; });
      el.addEventListener("input", () => {
        const out = this.shadowRoot.getElementById(`${el.id}-out`);
        if (out) out.textContent = `${el.value} %`;
        if (el.id === "soc") {
          this._draftSoc = Number(el.value);
          const big = $(".big"); if (big) big.firstChild.textContent = el.value;
          const fill = $(".battery .fill"); if (fill) fill.style.width = `${el.value}%`;
        }
      });
      el.addEventListener("change", () => {
        this._busy = false;
        if (el.id === "soc") return; // gemmes med knappen
        if (el.dataset.rule) this._send({ rules: { [el.dataset.rule]: { target: Number(el.value) } } });
        if (el.id === "once-target") this._send({ once: { target: Number(el.value) } });
      });
    });

    $("#soc-save")?.addEventListener("click", () => {
      const v = this._draftSoc ?? Number($("#soc").value);
      this._draftSoc = null;
      this._send({ soc: v });
    });

    $$("[data-mode]").forEach((b) => b.addEventListener("click", () => {
      if (b.dataset.mode === this._data.mode) return;
      this._confirm = b.dataset.mode;
      this._render(true);
      this.shadowRoot.getElementById("confirm-ok")?.focus();
    }));
    const close = () => { this._confirm = null; this._render(true); };
    $("#confirm-cancel")?.addEventListener("click", close);
    $("#scrim")?.addEventListener("click", close);
    $("#confirm-ok")?.addEventListener("click", () => {
      const mode = this._confirm;
      this._confirm = null;
      this._render(true);
      this._send({ mode });
    });
    $("#cmd-retry")?.addEventListener("click", () => this._send({ retry: true }));

    // Statistik
    $$("[data-period]").forEach((b) => b.addEventListener("click", () => { this._period = b.dataset.period; this._render(true); }));
    $$("[data-ses]").forEach((b) => b.addEventListener("click", () => {
      this._openSession = this._openSession === b.dataset.ses ? null : b.dataset.ses;
      this._confirmDel = null; this._render(true);
    }));
    $("#show-all")?.addEventListener("click", () => { this._showAll = !this._showAll; this._render(true); });
    $$("[data-del]").forEach((b) => b.addEventListener("click", async () => {
      if (this._confirmDel !== b.dataset.del) { this._confirmDel = b.dataset.del; this._render(true); return; }
      this._confirmDel = null;
      await this._hass.callWS({ type: "ladeplan/history_edit", session: b.dataset.del, delete: true }).catch((e) => this._toast(e.message));
    }));
    $$("select[data-move]").forEach((el) => el.addEventListener("change", async () => {
      if (!el.value) return;
      await this._hass.callWS({ type: "ladeplan/history_edit", session: el.dataset.move, car: el.value }).catch((e) => this._toast(e.message));
    }));
    $("#csv")?.addEventListener("click", async () => {
      try {
        const vc = this._viewCar(this._data);
        const res = await this._hass.callWS({ type: "ladeplan/csv", car: vc.id });
        const blob = new Blob(["\ufeff" + res.csv], { type: "text/csv;charset=utf-8" });
        const a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = `ladeplan-${vc.name.replace(/[^\w.-]+/g, "_")}.csv`;
        document.body.appendChild(a); a.click(); a.remove();
        setTimeout(() => URL.revokeObjectURL(a.href), 5000);
      } catch (e) { this._toast(e.message || "Kunne ikke hente CSV"); }
    });

    // Biler
    $$("[data-choose]").forEach((b) => b.addEventListener("click", () => {
      this._view = b.dataset.choose;
      this._draftSoc = null;
      this._send({ select_car: b.dataset.choose });
    }));
    $$("[data-view]").forEach((b) => b.addEventListener("click", () => {
      this._view = b.dataset.view;
      this._draftSoc = null;
      this._render(true);
    }));
    $("#make-active")?.addEventListener("click", (e) => this._send({ select_car: e.currentTarget.dataset.car }));
    $("#add-car")?.addEventListener("click", () => { this._carEdit = { id: null }; this._render(true); });
    $("#car-settings")?.addEventListener("click", () => {
      this._carEdit = { id: this._viewCar(this._data).id }; this._render(true);
    });
    $$("[data-draft]").forEach((el) => el.addEventListener("input", () => {
      if (!this._carEdit) return;
      this._carEdit.draft = { ...(this._carEdit.draft || {}), [el.dataset.draft]: el.value };
    }));
    $("#cs-stats")?.addEventListener("change", (e) => {
      if (this._carEdit) this._carEdit.draft = { ...(this._carEdit.draft || {}), stats: e.target.checked };
    });
    $("#cs-default")?.addEventListener("change", (e) => {
      if (this._carEdit) this._carEdit.draft = { ...(this._carEdit.draft || {}), def: e.target.checked };
    });
    const closeCar = () => { this._carEdit = null; this._render(true); };
    $("#cs-cancel")?.addEventListener("click", closeCar);
    $("#car-scrim")?.addEventListener("click", closeCar);
    $("#cs-save")?.addEventListener("click", () => {
      const val = (id) => this.shadowRoot.getElementById(id)?.value ?? "";
      const base = { name: val("cs-name").trim(), capacity: Number(val("cs-cap")), power: Number(val("cs-pow")) };
      const id = this._carEdit.id;
      const makeDefault = (this._carEdit.draft || {}).def ?? this.shadowRoot.getElementById("cs-default")?.checked;
      this._editDraft = this._carEdit.draft;
      this._carEdit = null;
      if (!id) {
        this._send({ add_car: base });
      } else {
        const dr = this._editDraft || {};
        const payload = { car_settings: { id, ...base, soc_sensor: val("cs-soc").trim(), limit_sensor: val("cs-lim").trim(),
          odometer_sensor: val("cs-odo").trim(), stats: dr.stats ?? this.shadowRoot.getElementById("cs-stats")?.checked ?? true } };
        if (makeDefault) payload.default_car = id;
        this._send(payload);
      }
    });
    $$("[data-forget]").forEach((b) => b.addEventListener("click", () => {
      const key = b.dataset.forget;
      this._send({ forget_auth: key });
    }));
    $("#cs-delete")?.addEventListener("click", () => {
      if (!this._carEdit.confirmDelete) { this._carEdit.confirmDelete = true; this._render(true); return; }
      const id = this._carEdit.id;
      this._carEdit = null;
      this._view = null;
      this._send({ delete_car: id });
    });

    $$("ha-switch[data-day]").forEach((el) => el.addEventListener("change", () =>
      this._send({ rules: { [el.dataset.day]: { active: el.checked } } })));
    $$("select[data-rule]").forEach((el) => el.addEventListener("change", () =>
      this._send({ rules: { [el.dataset.rule]: { target: Number(el.value) } } })));
    $("#copy-mon")?.addEventListener("click", () => {
      const m = this._viewCar(this._data).rules.man;
      const copy = { time: m.time, target: m.target, active: m.active !== false };
      this._send({ rules: { tir: copy, ons: copy, tor: copy, fre: copy } });
    });

    $$('input[type="time"]').forEach((el) => el.addEventListener("change", () => {
      if (!el.value) return;
      if (el.dataset.rule) this._send({ rules: { [el.dataset.rule]: { time: el.value } } });
      if (el.id === "once-time") this._send({ once: { time: el.value } });
    }));
    $$('input[type="time"]').forEach((el) => el.addEventListener("blur", () => { if (this._pending) this._render(true); }));

    $("#once-active")?.addEventListener("change", (e) => this._send({ once: { active: e.target.checked } }));
  }
}

const STYLE = `<style>
:host { display:block; min-height:100vh; background:var(--primary-background-color); color:var(--primary-text-color);
  font-family:var(--paper-font-body1_-_font-family, inherit); --lp-on: var(--success-color, #43a047); --lp-radius: var(--ha-card-border-radius, 12px); }
.toolbar { display:flex; align-items:center; height:var(--header-height, 56px); padding:0 12px; gap:4px;
  background:var(--app-header-background-color); color:var(--app-header-text-color, var(--text-primary-color));
  border-bottom:var(--app-header-border-bottom, none); padding-top:env(safe-area-inset-top, 0px); }
.toolbar .title { font-size:20px; margin-left:8px; }
.wrap { max-width:560px; margin:0 auto; padding:12px 12px calc(24px + env(safe-area-inset-bottom, 0px)); display:flex; flex-direction:column; gap:12px; }
.card { background:var(--ha-card-background, var(--card-background-color)); border-radius:var(--lp-radius);
  border:1px solid var(--divider-color); padding:14px 16px; display:flex; flex-direction:column; gap:6px; }
.hero.ask { border-color:var(--primary-color); box-shadow:0 0 0 1px var(--primary-color) inset; }
.row { display:flex; align-items:center; } .between { justify-content:space-between; } .gap { gap:10px; }
.big { font-size:44px; font-weight:500; line-height:1; } .unit { font-size:20px; margin-left:2px; color:var(--secondary-text-color); }
.status { display:flex; align-items:center; gap:6px; margin-top:6px; font-size:14px; color:var(--secondary-text-color); }
.status ha-icon { --mdc-icon-size:18px; } .status.on { color:var(--lp-on); }
.car { --mdc-icon-size:44px; color:var(--secondary-text-color); }
.battery { position:relative; height:14px; border-radius:7px; background:var(--secondary-background-color, rgba(127,127,127,.15)); margin:10px 0 4px; overflow:visible; }
.battery .fill { height:100%; border-radius:7px; background:var(--disabled-text-color, #9e9e9e); transition:width .3s; }
.battery .fill.on { background:var(--lp-on); } .battery .fill.idle { background:var(--primary-color); }
.battery .target { position:absolute; top:-4px; bottom:-4px; width:2px; background:var(--primary-text-color); border-radius:1px; }
.live { display:flex; flex-direction:column; gap:6px; padding:10px 12px; margin-top:4px; border-radius:10px;
  background:rgba(var(--rgb-success-color, 67,160,71), .10); }
.lv { display:flex; align-items:center; gap:6px; font-size:22px; font-weight:500; color:var(--lp-on); }
.lv ha-icon { --mdc-icon-size:22px; } .lv .unit { font-size:14px; }
.ph { display:grid; grid-template-columns:22px 1fr 62px; align-items:center; gap:8px; font-size:13px; color:var(--secondary-text-color); }
.ph .pbar { height:6px; border-radius:3px; background:var(--divider-color); overflow:hidden; }
.ph .pbar div { height:100%; background:var(--disabled-text-color, #9e9e9e); }
.ph.on .pbar div { background:var(--lp-on); } .ph.on { color:var(--primary-text-color); }
.ph .pkw { text-align:right; }
.cmd .step { display:flex; align-items:center; gap:10px; font-size:14px; padding:2px 0; color:var(--secondary-text-color); }
.cmd .step ha-icon { --mdc-icon-size:20px; }
.cmd .step.done { color:var(--primary-text-color); } .cmd .step.done ha-icon { color:var(--lp-on); }
.cmd .step.active { color:var(--primary-text-color); } .cmd .step.active ha-icon { color:var(--primary-color); animation:spin 1s linear infinite; }
.cmd .step.bad ha-icon { color:var(--error-color, #db4437); } .cmd .step.bad { color:var(--primary-text-color); }
.cmd .step.warn ha-icon { color:var(--warning-color, #ffa600); }
.cmd.failed { border-color:var(--error-color, #db4437); }
.cmd button { align-self:flex-start; margin-top:4px; }
@keyframes spin { to { transform:rotate(360deg); } }
@media (prefers-reduced-motion: reduce) { .cmd .step.active ha-icon { animation:none; } }
.scrim { position:fixed; inset:0; background:rgba(0,0,0,.45); z-index:10; }
.sheet { position:fixed; left:50%; bottom:0; transform:translateX(-50%); width:min(560px, 100%); box-sizing:border-box; z-index:11;
  background:var(--ha-card-background, var(--card-background-color)); border-radius:16px 16px 0 0; padding:20px 20px calc(20px + env(safe-area-inset-bottom, 0px));
  display:flex; flex-direction:column; gap:10px; box-shadow:0 -4px 24px rgba(0,0,0,.25); }
@media (min-width: 620px) { .sheet { bottom:auto; top:50%; transform:translate(-50%, -50%); border-radius:16px; width:420px; } }
.sheet-icon { --mdc-icon-size:32px; color:var(--primary-color); } .sheet-icon.danger { color:var(--error-color, #db4437); }
.sheet-title { font-size:20px; font-weight:500; }
.sheet-actions { display:grid; grid-template-columns:1fr 1fr; gap:10px; margin-top:8px; }
.sheet-actions button { padding:12px; }
button.primary.danger { background:var(--error-color, #db4437); border-color:var(--error-color, #db4437); }
.chips { display:flex; gap:8px; flex-wrap:wrap; }
.chip { font-size:12px; padding:3px 10px; border-radius:99px; background:rgba(var(--rgb-primary-color, 3,169,244), .12); color:var(--primary-color); }
button.chip { font-size:14px; padding:8px 14px; background:var(--ha-card-background, var(--card-background-color)); color:var(--primary-text-color);
  border:1px solid var(--divider-color); display:flex; align-items:center; gap:6px; }
button.chip.sel { border:2px solid var(--primary-color); color:var(--primary-color); background:rgba(var(--rgb-primary-color, 3,169,244), .08); }
button.chip.add { padding:8px 10px; } button.chip.add ha-icon { --mdc-icon-size:18px; }
.dot { width:8px; height:8px; border-radius:50%; background:var(--lp-on); display:inline-block; }
.choose { border:2px solid var(--primary-color); }
.choose .h { display:flex; align-items:center; gap:6px; }
.choose-btns { display:grid; grid-template-columns:repeat(auto-fit, minmax(90px, 1fr)); gap:8px; }
.choose-btns button { padding:12px 6px; }
.icon-btn { border:none; padding:6px; color:var(--secondary-text-color); }
.lv.off { color:var(--secondary-text-color); }
.sheet label { font-size:14px; } .sheet input[type=text], .sheet input[type=number] { font:inherit; color:inherit; width:55%;
  background:var(--secondary-background-color, transparent); border:1px solid var(--divider-color); border-radius:8px; padding:8px; box-sizing:border-box; }
.danger-text { color:var(--error-color, #db4437); align-self:center; }
.stats .tabs { display:grid; grid-template-columns:repeat(4, 1fr); gap:6px; }
.stats .tabs button { padding:7px 2px; font-size:12.5px; color:var(--secondary-text-color); }
.stats .tabs button.sel { border:2px solid var(--primary-color); color:var(--primary-color); background:rgba(var(--rgb-primary-color, 3,169,244), .08); }
.kpis { display:grid; grid-template-columns:1fr 1fr; gap:8px; }
.kpi { background:var(--secondary-background-color, rgba(127,127,127,.08)); border-radius:10px; padding:8px 10px; display:flex; flex-direction:column; gap:2px; }
.kl { font-size:12px; color:var(--secondary-text-color); } .kv { font-size:19px; font-weight:500; }
.tr { font-size:12px; } .good { color:var(--lp-on); } .bad { color:var(--error-color, #db4437); }
.cur { display:flex; align-items:center; gap:6px; font-size:14px; color:var(--lp-on); }
.h2 { font-weight:500; margin-top:6px; }
.mbars { display:flex; align-items:flex-end; gap:4px; height:70px; }
.mbar { flex:1; height:100%; display:flex; flex-direction:column; justify-content:flex-end; align-items:center; gap:2px; }
.mbar span { font-size:10px; color:var(--secondary-text-color); }
.mfill { width:100%; border-radius:3px 3px 0 0; background:var(--disabled-text-color, #bdbdbd); opacity:.7; }
.mfill.now { background:var(--primary-color); opacity:1; }
.ses { border-top:1px solid var(--divider-color); }
.ses-head { width:100%; border:none; border-radius:0; padding:8px 0; display:grid; grid-template-columns:1fr auto; gap:2px 8px; text-align:left; align-items:center; }
.pill { font-size:11px; padding:1px 8px; border-radius:99px; background:rgba(var(--rgb-success-color, 67,160,71), .15); color:var(--lp-on); justify-self:end; }
.pill.warn { background:rgba(var(--rgb-warning-color, 255,166,0), .18); color:var(--primary-text-color); }
.ses-detail { display:flex; flex-direction:column; gap:6px; padding:0 0 10px; }
.pline { stroke:var(--primary-color); stroke-width:1.5; }
.sw.line { height:2px; background:var(--primary-color); vertical-align:3px; }
.ses-detail select { font:inherit; color:inherit; background:var(--secondary-background-color, transparent); border:1px solid var(--divider-color); border-radius:8px; padding:6px; color-scheme:light dark; }
.mline { display:flex; align-items:center; gap:6px; font-size:13px; color:var(--secondary-text-color); }
.mline ha-icon { --mdc-icon-size:18px; } .mline.good { color:var(--lp-on); }
.spin { animation:spin 1s linear infinite; }
.ptabs { display:grid; grid-template-columns:1fr 1fr; gap:6px; }
.ptabs button { padding:8px; color:var(--secondary-text-color); }
.ptabs button.sel { border:2px solid var(--primary-color); color:var(--primary-color); background:rgba(var(--rgb-primary-color, 3,169,244), .08); }
.ptabs button:disabled { opacity:.5; }
.pstats { display:grid; grid-template-columns:repeat(3, 1fr); gap:6px; text-align:center; }
.pstats > div { display:flex; flex-direction:column; } .pstats b { font-size:17px; }
.cheap-t { color:var(--lp-on); } .mid-t { color:var(--warning-color, #ffa600); } .dear-t { color:var(--error-color, #db4437); }
.pread { position:sticky; top:calc(var(--header-height, 56px) + env(safe-area-inset-top, 0px)); z-index:2; display:grid; grid-template-columns:1fr auto; gap:0 8px;
  align-items:center; padding:8px 10px; border-radius:10px; background:var(--secondary-background-color, rgba(127,127,127,.1)); }
.pread .pr-price { font-size:20px; font-weight:500; justify-self:end; } .pread .muted { grid-column:1 / -1; }
.pchart { display:flex; flex-direction:column; user-select:none; -webkit-user-select:none; -webkit-touch-callout:none; cursor:crosshair; }
.pchart.scrub { outline:2px solid var(--primary-color); outline-offset:2px; border-radius:6px; }
.prow { display:grid; grid-template-columns:22px 1fr 40px; gap:8px; align-items:center; padding:1px 0; }
.prow .ph-l, .prow .ph-r { font-size:12px; color:var(--secondary-text-color); font-variant-numeric:tabular-nums; }
.prow .ph-r { text-align:right; } .prow.now .ph-l { color:var(--primary-color); font-weight:600; }
.pbars { display:flex; flex-direction:column; gap:0; }
.pq { position:relative; height:4px; display:flex; align-items:center; padding:2px 0; }
.pq .pfill { display:block; height:4px; border-radius:2px; overflow:hidden; }
.pq .pnet { display:block; height:100%; background:rgba(0,0,0,.28); }
.pq.cheap .pfill { background:var(--lp-on); } .pq.mid .pfill { background:var(--warning-color, #ffa600); } .pq.dear .pfill { background:var(--error-color, #db4437); }
.pq.past .pfill { opacity:.3; } .pq.fc .pfill { opacity:.55; }
.pq.sel .pfill { outline:2px solid var(--primary-text-color); outline-offset:1px; }
.pchg { position:absolute; left:-6px; top:0; bottom:0; width:3px; border-radius:2px; background:var(--primary-color); }
.sw.cheap { background:var(--lp-on); } .sw.mid { background:var(--warning-color, #ffa600); } .sw.dear { background:var(--error-color, #db4437); }
.sw.netc { background:#555; } .sw.chg { background:var(--primary-color); }
.legend { flex-wrap:wrap; }
.ask-text { font-weight:500; margin-top:4px; }
input[type=range] { flex:1; width:100%; accent-color:var(--primary-color); min-height:32px; }
input[type=time] { font:inherit; color:inherit; background:var(--secondary-background-color, transparent); border:1px solid var(--divider-color);
  border-radius:8px; padding:6px 8px; margin-left:8px; color-scheme:light dark; }
button { font:inherit; color:inherit; background:transparent; border:1px solid var(--divider-color); border-radius:8px; padding:8px 14px; cursor:pointer; }
button.primary { background:var(--primary-color); color:var(--text-primary-color, #fff); border-color:var(--primary-color); }
.seg { display:grid; grid-template-columns:repeat(3, 1fr); gap:8px; }
.seg button { display:flex; flex-direction:column; align-items:center; gap:4px; padding:12px 4px; border-radius:var(--lp-radius);
  background:var(--ha-card-background, var(--card-background-color)); color:var(--secondary-text-color); }
.seg button.sel { border:2px solid var(--primary-color); color:var(--primary-color); background:rgba(var(--rgb-primary-color, 3,169,244), .08); }
.h { font-weight:500; font-size:16px; } .main { font-size:26px; font-weight:500; margin-top:2px; }
.muted { color:var(--secondary-text-color); } .small { font-size:12.5px; }
.chip { font-size:12px; padding:3px 10px; border-radius:99px; background:rgba(var(--rgb-primary-color, 3,169,244), .12); color:var(--primary-color); }
.note { font-size:13px; padding:6px 10px; border-radius:8px; background:rgba(var(--rgb-warning-color, 255,166,0), .14); color:var(--primary-text-color); }
.chart { width:100%; height:auto; margin-top:8px; }
.bar { fill:var(--disabled-text-color, #bdbdbd); opacity:.55; } .bar.fc { opacity:.3; } .bar.after { opacity:.18; }
.bar.on { fill:var(--lp-on); opacity:1; }
.nowl { stroke:var(--primary-text-color); stroke-width:1.5; } .dl { stroke:var(--primary-color); stroke-width:1.5; stroke-dasharray:3 3; }
.lbl { font-size:10px; fill:var(--secondary-text-color); }
.legend { display:flex; gap:14px; align-items:center; font-size:12.5px; }
.sw { display:inline-block; width:10px; height:10px; border-radius:2px; background:var(--disabled-text-color, #bdbdbd); margin-right:5px; vertical-align:-1px; }
.sw.on { background:var(--lp-on); }
.rule { display:grid; grid-template-columns:1fr; gap:8px; padding:10px 0 4px; }
.rule.bordered { border-top:1px solid var(--divider-color); }
.rt { display:flex; align-items:center; gap:10px; } .rt ha-icon { color:var(--secondary-text-color); }
label { display:flex; align-items:center; justify-content:space-between; font-size:14px; gap:8px; }
.tgt { display:grid; grid-template-columns:auto 1fr; } .tgt input { grid-column:1 / -1; }
.foot { text-align:center; font-size:12.5px; color:var(--secondary-text-color); } .foot a { color:var(--primary-color); }
.day { display:grid; grid-template-columns:auto minmax(0, 1fr) 84px 76px; align-items:center; gap:8px; padding:8px 0; border-top:1px solid var(--divider-color); }
.day .dn { min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
/* iOS giver tidsfelter en fast indbygget bredde – fjern den, så feltet holder sig i sin kolonne */
.day input[type=time], .day select { width:100%; min-width:0; max-width:100%; box-sizing:border-box; margin:0; }
.day input[type=time] { -webkit-appearance:none; appearance:none; display:block; padding:6px 4px; text-align:center; font-variant-numeric:tabular-nums; }
.day input[type=time]::-webkit-date-and-time-value { text-align:center; margin:0; }
.day input[type=time]::-webkit-calendar-picker-indicator { display:none; }
@media (max-width: 380px) { .day { grid-template-columns:auto minmax(0, 1fr) 74px 70px; gap:6px; } .day input[type=time], .day select { font-size:14px; } }
.day.head { border-top:none; padding:2px 0 0; font-size:12.5px; color:var(--secondary-text-color); }
.day.head span:nth-child(3), .day.head span:nth-child(4) { text-align:center; }
.src { display:flex; gap:8px; align-items:flex-start; font-size:13.5px; margin-top:2px; }
.src ha-icon { --mdc-icon-size:18px; color:var(--secondary-text-color); margin-top:1px; }
.src.stale ha-icon { color:var(--warning-color, #ffa600); }
.day .dn { font-size:15px; } .day.off .dn { color:var(--secondary-text-color); }
.day.next .dn { font-weight:500; color:var(--primary-color); }
.day input[type=time] { margin-left:0; } .day .free { grid-column:3 / 5; text-align:right; }
select { font:inherit; color:inherit; background:var(--secondary-background-color, transparent); border:1px solid var(--divider-color); border-radius:8px; padding:6px 4px; color-scheme:light dark; }
button.link { border:none; padding:8px 0 0; color:var(--primary-color); text-align:left; }
@media (min-width: 620px) { .rule.bordered { grid-template-columns: 1fr 1fr 1.3fr; align-items:center; } .tgt { grid-template-columns:auto 1fr; } }
</style>`;

customElements.define("ladeplan-panel", LadeplanPanel);
