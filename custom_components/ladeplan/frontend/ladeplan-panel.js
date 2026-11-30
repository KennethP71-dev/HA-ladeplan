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
const TARGETS = [50, 60, 70, 75, 80, 85, 90, 95, 100];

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
      ${this._onceCard(d)}
      ${this._rulesCard(d)}
      ${this._viewCard(d)}
      <div class="foot"><a href="/config/integrations/integration/ladeplan">Indstillinger for ladere og priser</a></div>
    </div>${this._confirmSheet(d)}${this._carSheet(d)}`;
    this._wireMenu();
    this._wire();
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
      ${mins != null ? `<div class="muted small">${esc(def ? def.name : "")} vælges automatisk om ${mins} min</div>` : ""}
    </div>`;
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
        <label>Standardbil<ha-switch id="cs-default" ${isDefault ? "checked disabled" : dr.def ? "checked" : ""}></ha-switch></label>
        <div class="muted small">Standardbilen vælges, når ingen svarer på, hvilken bil der er sat i.</div>` : ""}
        <div class="sheet-actions">
          <button id="cs-cancel">Annuller</button>
          <button id="cs-save" class="primary">${c ? "Gem" : "Tilføj"}</button>
        </div>
        ${c && d.cars.length > 1 ? `<button id="cs-delete" class="link danger-text">${s.confirmDelete ? `Tryk igen for at slette ${esc(c.name)}` : "Slet bil"}</button>` : ""}
      </div>`;
  }

  _hero(d) {
    const c = this._viewCar(d);
    const here = this._atCharger(d);
    const soc = this._draftSoc ?? Math.round(c.soc);
    const target = here && d.plan ? d.plan.target : 80;
    const tone = here && (d.status === "lader" || d.status === "lad_nu") ? "on" : here && d.plugged ? "idle" : "off";
    const ask = here && d.plugged && d.needs_soc && d.car_confirmed;
    const when = c.soc_set_at ? `${fmtDay(c.soc_set_at)} ${fmtTime(c.soc_set_at)}` : null;
    const setAt = !when ? "ikke angivet endnu"
      : c.soc_source === "bil" ? `fra bilen ${when}` : `angivet ${when}`;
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
      <div class="battery"><div class="fill ${tone}" style="width:${soc}%"></div><div class="target" style="left:${target}%" title="Mål ${target} %"></div></div>
      ${here ? this._live(d) : ""}
      ${ask ? `<div class="ask-text">${esc(c.name)} er sat i. Hvor meget strøm er der på?</div>` : ""}
      <div class="row gap">
        <input id="soc" type="range" min="0" max="100" step="1" value="${soc}" aria-label="Batteri nu">
        <button id="soc-save" class="${ask ? "primary" : ""}">${ask ? "Gem" : c.soc_source === "bil" ? "Overstyr" : "Ret"}</button>
      </div>
      <div class="muted small">Anslået ud fra ladningen · ${setAt}${limit != null ? ` · bilens ladegrænse ${limit} %` : ""}</div>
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
      ${this._chart(d)}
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
      <div class="row between"><div class="h">Ugeplan${d.cars.length > 1 ? ` for ${esc(this._viewCar(d).name)}` : ""}</div><div class="muted small">Klar kl. · mål</div></div>
      ${rows}
      <button id="copy-mon" class="link">Kopiér mandag til tirsdag–fredag</button>
    </div>`;
  }

  _target(id, value, rule = "") {
    return `<label class="tgt">Mål <b id="${id}-out">${value} %</b>
      <input id="${id}" ${rule ? `data-rule="${rule}" data-field="target"` : ""} type="range" min="20" max="100" step="5" value="${value}"></label>`;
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
      this._carEdit = null;
      if (!id) {
        this._send({ add_car: base });
      } else {
        const payload = { car_settings: { id, ...base, soc_sensor: val("cs-soc").trim(), limit_sensor: val("cs-lim").trim() } };
        if (makeDefault) payload.default_car = id;
        this._send(payload);
      }
    });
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
.day { display:grid; grid-template-columns:auto 1fr auto auto; align-items:center; gap:8px; padding:8px 0; border-top:1px solid var(--divider-color); }
.day .dn { font-size:15px; } .day.off .dn { color:var(--secondary-text-color); }
.day.next .dn { font-weight:500; color:var(--primary-color); }
.day input[type=time] { margin-left:0; } .day .free { grid-column:3 / 5; text-align:right; }
select { font:inherit; color:inherit; background:var(--secondary-background-color, transparent); border:1px solid var(--divider-color); border-radius:8px; padding:6px 4px; color-scheme:light dark; }
button.link { border:none; padding:8px 0 0; color:var(--primary-color); text-align:left; }
@media (min-width: 620px) { .rule.bordered { grid-template-columns: 1fr 1fr 1.3fr; align-items:center; } .tgt { grid-template-columns:auto 1fr; } }
</style>`;

customElements.define("ladeplan-panel", LadeplanPanel);
