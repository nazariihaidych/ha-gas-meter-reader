// Gas Meter Reader sidebar panel: upload a photo, review readings, calibrate regions.
// Plain web component, no build step.

const DOMAIN = "gas_meter_reader";
const REGION_COLORS = { reading: "#e53935", meter_id: "#1e88e5" };
const REGION_LABELS = { reading: "Reading digits", meter_id: "Meter id" };
const STATUS_LABELS = {
  ok: "OK",
  needs_review: "Needs review",
  meter_mismatch: "Meter id changed?",
  ocr_failed: "Could not read",
  awaiting_manual: "Enter by hand",
  rejected: "Rejected",
};

const esc = (v) =>
  String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

const fmtTime = (iso) => {
  if (!iso) return "—";
  const d = new Date(iso);
  return isNaN(d) ? iso : d.toLocaleString();
};

const fmtValue = (v, decimals = 3) => (v === null || v === undefined ? "—" : Number(v).toFixed(decimals));

class GasMeterReaderPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._profiles = [];
    this._entryId = localStorage.getItem(`${DOMAIN}_entry`) || null;
    this._history = [];
    this._message = null;
    this._busy = false;
    this._thumbs = new Map();
    this._tab = "home";
    this._cal = null; // working copy of calibration
    this._calImage = null; // HTMLImageElement
    this._calRegion = "reading";
    this._drag = null;
    this._loaded = false;
  }

  set hass(hass) {
    this._hass = hass;
    if (!this._loaded) {
      this._loaded = true;
      this._refresh();
    }
  }

  get hass() {
    return this._hass;
  }

  set narrow(v) {
    this._narrow = v;
  }

  set panel(v) {
    this._panel = v;
  }

  get profile() {
    return this._profiles.find((p) => p.entry_id === this._entryId) || this._profiles[0] || null;
  }

  get isAdmin() {
    return Boolean(this._hass?.user?.is_admin);
  }

  async _ws(type, data = {}) {
    return this._hass.callWS({ type: `${DOMAIN}/${type}`, ...data });
  }

  async _refresh() {
    try {
      this._profiles = await this._ws("profiles");
      const p = this.profile;
      this._entryId = p?.entry_id || null;
      if (p) {
        this._history = await this._ws("history", { entry_id: p.entry_id, limit: 50 });
        if (!this._cal || this._cal.entry_id !== p.entry_id) {
          this._cal = { entry_id: p.entry_id, ...structuredClone(p.calibration) };
          this._calImage = null;
        }
      }
    } catch (err) {
      this._message = { error: true, text: err.message || String(err) };
    }
    this._render();
  }

  _say(text, error = false) {
    this._message = { text, error };
    this._render();
  }

  async _run(fn) {
    if (this._busy) return;
    this._busy = true;
    this._render();
    try {
      await fn();
    } catch (err) {
      this._message = { error: true, text: err.message || err.body?.message || String(err) };
    } finally {
      this._busy = false;
      await this._refresh();
    }
  }

  // ------------------------------------------------------------------ actions

  async _upload(file) {
    const p = this.profile;
    if (!file || !p) return;
    await this._run(async () => {
      this._message = { text: "Reading the photo… this can take a few seconds." };
      this._render();
      const body = new FormData();
      body.append("file", file, file.name || "meter.jpg");
      const resp = await this._hass.fetchWithAuth(`/api/${DOMAIN}/upload/${p.entry_id}`, { method: "POST", body });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.message || resp.statusText);
      const reasons = (data.reasons || []).join("; ");
      this._message = {
        error: data.status !== "ok",
        text:
          data.status === "ok"
            ? `Saved: ${fmtValue(data.value)} m³ (meter ${data.meter_id}).`
            : `${STATUS_LABELS[data.status] || data.status}: ${reasons || "check the reading below."}`,
      };
    });
  }

  async _resolve(recordId, opts) {
    const p = this.profile;
    await this._run(async () => {
      await this._ws("resolve", { entry_id: p.entry_id, record_id: recordId, ...opts });
      this._message = { text: opts.reject ? "Reading rejected." : "Reading saved." };
    });
  }

  async _reprocess(recordId, commit) {
    const p = this.profile;
    await this._run(async () => {
      const r = await this._ws("reprocess", { entry_id: p.entry_id, record_id: recordId, commit });
      const ocr = r.ocr || {};
      this._message = {
        error: r.status !== "ok",
        text:
          `Read ${ocr.raw_reading || "nothing"} (value ${fmtValue(r.value)}), meter id "${ocr.meter_id || "—"}": ` +
          `${STATUS_LABELS[r.status] || r.status}${r.reasons?.length ? " — " + r.reasons.join("; ") : ""}` +
          (ocr.notes ? ` (model notes: ${ocr.notes})` : "") +
          (commit ? "" : " — not saved."),
      };
    });
  }

  async _manual(value) {
    const p = this.profile;
    await this._run(async () => {
      await this._ws("manual_reading", { entry_id: p.entry_id, value });
      this._message = { text: "Reading saved." };
    });
  }

  async _setMeterId(meterId) {
    const p = this.profile;
    await this._run(async () => {
      await this._ws("set_meter_id", { entry_id: p.entry_id, meter_id: meterId });
      this._message = { text: `Meter id changed to ${meterId}.` };
    });
  }

  async _sendReminder() {
    const p = this.profile;
    await this._run(async () => {
      await this._ws("send_reminder", { entry_id: p.entry_id });
      this._message = { text: "Reminder sent." };
    });
  }

  async _saveCalibration() {
    const p = this.profile;
    const c = this._cal;
    await this._run(async () => {
      await this._ws("save_calibration", {
        entry_id: p.entry_id,
        calibration: {
          rotation: c.rotation,
          integer_digits: c.integer_digits || null,
          decimal_digits: c.decimal_digits ?? 0,
          meter_id_hint: c.meter_id_hint || "",
          regions: c.regions,
        },
      });
      this._cal = null; // reload from server
      this._message = { text: "Calibration saved." };
    });
  }

  // ------------------------------------------------------------------- images

  async _thumb(recordId) {
    if (this._thumbs.has(recordId)) return this._thumbs.get(recordId);
    const p = this.profile;
    const promise = this._hass
      .fetchWithAuth(`/api/${DOMAIN}/photo/${p.entry_id}/${recordId}`)
      .then((r) => (r.ok ? r.blob() : null))
      .then((b) => (b ? URL.createObjectURL(b) : null));
    this._thumbs.set(recordId, promise);
    return promise;
  }

  async _fillThumbs() {
    for (const img of this.shadowRoot.querySelectorAll("img[data-record]")) {
      const url = await this._thumb(img.dataset.record);
      if (url) img.src = url;
    }
  }

  async _loadCalImage() {
    const p = this.profile;
    if (!p?.last_photo) return;
    const resp = await this._hass.fetchWithAuth(
      `/api/${DOMAIN}/calibration_image/${p.entry_id}?rotation=${this._cal.rotation}`
    );
    if (!resp.ok) return;
    const url = URL.createObjectURL(await resp.blob());
    const img = new Image();
    img.onload = () => {
      this._calImage = img;
      this._drawCanvas();
    };
    img.src = url;
  }

  _drawCanvas() {
    const canvas = this.shadowRoot.querySelector("canvas");
    if (!canvas) return;
    const img = this._calImage;
    if (!img) {
      this._loadCalImage();
      return;
    }
    const maxW = Math.min(canvas.parentElement.clientWidth || 800, 900);
    const scale = maxW / img.naturalWidth;
    canvas.width = Math.round(img.naturalWidth * scale);
    canvas.height = Math.round(img.naturalHeight * scale);
    const ctx = canvas.getContext("2d");
    ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
    const regions = { ...this._cal.regions };
    if (this._drag?.rect) regions[this._calRegion] = this._drag.rect;
    for (const [key, r] of Object.entries(regions)) {
      if (!r) continue;
      ctx.lineWidth = 3;
      ctx.strokeStyle = REGION_COLORS[key];
      ctx.fillStyle = REGION_COLORS[key] + "22";
      const x = r.x * canvas.width, y = r.y * canvas.height, w = r.w * canvas.width, h = r.h * canvas.height;
      ctx.fillRect(x, y, w, h);
      ctx.strokeRect(x, y, w, h);
      ctx.font = "bold 14px sans-serif";
      ctx.fillStyle = REGION_COLORS[key];
      ctx.fillText(REGION_LABELS[key], x + 4, Math.max(14, y - 4));
    }
  }

  _bindCanvas() {
    const canvas = this.shadowRoot.querySelector("canvas");
    if (!canvas) return;
    const pos = (ev) => {
      const b = canvas.getBoundingClientRect();
      return {
        x: Math.min(1, Math.max(0, (ev.clientX - b.left) / b.width)),
        y: Math.min(1, Math.max(0, (ev.clientY - b.top) / b.height)),
      };
    };
    canvas.addEventListener("pointerdown", (ev) => {
      canvas.setPointerCapture(ev.pointerId);
      this._drag = { start: pos(ev), rect: null };
    });
    canvas.addEventListener("pointermove", (ev) => {
      if (!this._drag) return;
      const a = this._drag.start, b = pos(ev);
      this._drag.rect = {
        x: Math.min(a.x, b.x),
        y: Math.min(a.y, b.y),
        w: Math.abs(a.x - b.x),
        h: Math.abs(a.y - b.y),
      };
      this._drawCanvas();
    });
    const end = () => {
      if (this._drag?.rect && this._drag.rect.w > 0.01 && this._drag.rect.h > 0.01) {
        this._cal.regions = { ...this._cal.regions, [this._calRegion]: this._drag.rect };
      }
      this._drag = null;
      this._drawCanvas();
    };
    canvas.addEventListener("pointerup", end);
    canvas.addEventListener("pointercancel", end);
  }

  // ------------------------------------------------------------------- render

  _render() {
    const p = this.profile;
    const busy = this._busy ? "disabled" : "";
    const msg = this._message
      ? `<div class="msg ${this._message.error ? "err" : ""}">${esc(this._message.text)}</div>`
      : "";

    let body;
    if (!p) {
      body = `<div class="card">No gas meter profile yet. Add one in Settings → Devices &amp; services → Add integration → Gas Meter Reader.</div>`;
    } else if (this._tab === "calibrate") {
      body = this._renderCalibration(p, busy);
    } else if (this._tab === "history") {
      body = this._renderHistory(p);
    } else {
      body = this._renderHome(p, busy);
    }

    const select =
      this._profiles.length > 1
        ? `<select id="profile">${this._profiles
            .map((x) => `<option value="${esc(x.entry_id)}" ${x.entry_id === p?.entry_id ? "selected" : ""}>${esc(x.name)} (${esc(x.house_id)})</option>`)
            .join("")}</select>`
        : p
          ? `<span class="sub">${esc(p.name)} · house ${esc(p.house_id)}</span>`
          : "";

    const tabs = ["home", "history", ...(this.isAdmin ? ["calibrate"] : [])]
      .map((t) => `<button class="tab ${t === this._tab ? "active" : ""}" data-tab="${t}">${{ home: "Meter", history: "History", calibrate: "Calibrate" }[t]}</button>`)
      .join("");

    this.shadowRoot.innerHTML = `
      <style>${STYLE}</style>
      <div class="top">
        <h1>Gas meter</h1>
        ${select}
      </div>
      <div class="tabs">${tabs}</div>
      <div class="content">${msg}${body}</div>`;
    this._bind();
    this._fillThumbs();
    if (this._tab === "calibrate") {
      this._drawCanvas();
      this._bindCanvas();
    }
  }

  _renderHome(p, busy) {
    const last = p.last_reading;
    const pending = p.pending
      .map((r) => {
        const mismatch = r.status === "meter_mismatch";
        return `
        <div class="pending">
          ${r.path ? `<img class="thumb" data-record="${esc(r.id)}" alt="meter photo">` : ""}
          <div class="grow">
            <div><b>${esc(STATUS_LABELS[r.status] || r.status)}</b> · ${esc(fmtTime(r.taken_at))}</div>
            <div class="sub">${esc((r.reasons || []).join("; "))}</div>
            <div class="row">
              <input class="val" data-record="${esc(r.id)}" inputmode="decimal" placeholder="Reading, m³" value="${r.value ?? ""}">
              <button data-act="confirm" data-record="${esc(r.id)}" ${busy}>Confirm</button>
              ${mismatch ? `<button data-act="accept-meter" data-record="${esc(r.id)}" ${busy}>New meter ${esc(r.detected_meter_id)}</button>` : ""}
              ${r.path ? `<button class="flat" data-act="reread" data-record="${esc(r.id)}" ${busy}>Read again</button>` : ""}
              <button class="flat danger" data-act="reject" data-record="${esc(r.id)}" ${busy}>Reject</button>
            </div>
          </div>
        </div>`;
      })
      .join("");

    return `
      <div class="card stats">
        <div><div class="sub">Reading</div><div class="big">${fmtValue(last?.value)} <small>m³</small></div><div class="sub">${esc(fmtTime(last?.taken_at))}</div></div>
        <div><div class="sub">Meter id</div><div class="big">${esc(p.meter_id || "—")}</div><div class="sub">since ${esc(fmtTime(p.meters.at(-1)?.since))}</div></div>
        <div><div class="sub">Next reminder</div><div class="big small">${p.reminder.enabled ? esc(fmtTime(p.reminder.next_due) === "—" ? "now" : fmtTime(p.reminder.next_due)) : "off"}</div><div class="sub">every ${esc(p.reminder.interval_days)} days at ${esc(String(p.reminder.time).slice(0, 5))}</div></div>
      </div>

      <div class="card">
        <h2>Add a photo</h2>
        <p class="sub">Photograph the whole meter face, straight on, with the digits and the serial number visible.${p.ai_task_entity ? "" : " No AI Task entity is set, so you will type the reading."}</p>
        <label class="upload ${busy ? "disabled" : ""}">
          <input type="file" id="file" accept="image/jpeg,image/png,image/webp" capture="environment" ${busy}>
          <span>${this._busy ? "Working…" : "📷 Take or choose a photo"}</span>
        </label>
      </div>

      ${pending ? `<div class="card"><h2>Waiting for you</h2>${pending}</div>` : ""}

      <div class="card">
        <h2>Without a photo</h2>
        <div class="row">
          <input id="manual" inputmode="decimal" placeholder="Reading, m³">
          <button data-act="manual" ${busy}>Save reading</button>
          <button class="flat" data-act="remind" ${busy}>Send test reminder</button>
        </div>
      </div>

      ${this.isAdmin ? `
      <div class="card">
        <h2>Meter replaced?</h2>
        <p class="sub">Enter the new meter's id. Earlier readings stay with the old meter.</p>
        <div class="row">
          <input id="meterid" placeholder="New meter id" value="">
          <button data-act="meterid" ${busy}>Change meter id</button>
        </div>
        <p class="sub">Photos are saved in ${esc(p.storage_dir)}/YYYY/YYYY-MM/YYYY-MM-DD. Photos dropped in ${esc(p.inbox)} are read automatically.</p>
      </div>` : ""}`;
  }

  _renderHistory(p) {
    if (!this._history.length) return `<div class="card">No readings yet.</div>`;
    const rows = this._history
      .map(
        (r) => `<tr>
          <td>${r.path ? `<img class="thumb small" data-record="${esc(r.id)}" data-open="1" alt="">` : ""}</td>
          <td>${esc(fmtTime(r.taken_at))}</td>
          <td class="num">${fmtValue(r.value)}${r.manual ? " ✎" : ""}</td>
          <td>${esc(r.meter_id)}${r.detected_meter_id && r.detected_meter_id !== r.meter_id ? ` <span class="sub">(photo: ${esc(r.detected_meter_id)})</span>` : ""}</td>
          <td><span class="st ${esc(r.status)}">${esc(STATUS_LABELS[r.status] || r.status)}</span></td>
        </tr>`
      )
      .join("");
    return `<div class="card"><table>
      <thead><tr><th></th><th>Photo time</th><th>m³</th><th>Meter</th><th>Status</th></tr></thead>
      <tbody>${rows}</tbody></table></div>`;
  }

  _renderCalibration(p, busy) {
    const c = this._cal;
    if (!p.last_photo) return `<div class="card">Upload a photo first; calibration is drawn on it.</div>`;
    const regionButtons = Object.keys(REGION_LABELS)
      .map(
        (k) => `<label class="radio" style="--c:${REGION_COLORS[k]}">
          <input type="radio" name="region" value="${k}" ${k === this._calRegion ? "checked" : ""}> ${REGION_LABELS[k]}
          ${c.regions[k] ? `<button class="flat tiny" data-act="clear-region" data-region="${k}">clear</button>` : `<span class="sub">not set</span>`}
        </label>`
      )
      .join("");
    return `
      <div class="card">
        <h2>Calibration</h2>
        <p class="sub">Choose a region, then drag a box over it on the photo. The reading box should hold all counter drums, including the red ones. Regions are kept as fractions of the photo, so keep shooting from about the same place.</p>
        <div class="row">${regionButtons}</div>
        <div class="row">
          <span>Rotate:</span>
          ${[0, 90, 180, 270].map((d) => `<button class="${c.rotation === d ? "" : "flat"}" data-act="rotate" data-deg="${d}">${d}°</button>`).join("")}
        </div>
        <div class="canvas-wrap"><canvas></canvas></div>
        <div class="row">
          <label>Whole-number digits <input id="intdig" type="number" min="1" max="12" value="${c.integer_digits ?? ""}" placeholder="any"></label>
          <label>Fraction (red) digits <input id="decdig" type="number" min="0" max="4" value="${c.decimal_digits ?? 3}"></label>
        </div>
        <div class="row">
          <label class="grow">Where the meter id is printed (hint for the model)
            <input id="hint" value="${esc(c.meter_id_hint || "")}" placeholder="e.g. 8 digits after № under the counter"></label>
        </div>
        <div class="row">
          <button data-act="save-cal" ${busy}>Save calibration</button>
          <button class="flat" data-act="test-cal" ${busy}>Test on the last photo</button>
        </div>
        <p class="sub">Test reads the last photo with the <b>saved</b> calibration; save first.</p>
      </div>`;
  }

  _bind() {
    const root = this.shadowRoot;
    root.querySelector("#profile")?.addEventListener("change", (ev) => {
      this._entryId = ev.target.value;
      localStorage.setItem(`${DOMAIN}_entry`, this._entryId);
      this._cal = null;
      this._message = null;
      this._refresh();
    });
    root.querySelectorAll("[data-tab]").forEach((b) =>
      b.addEventListener("click", () => {
        this._tab = b.dataset.tab;
        this._render();
      })
    );
    root.querySelector("#file")?.addEventListener("change", (ev) => this._upload(ev.target.files?.[0]));
    root.querySelectorAll('input[name="region"]').forEach((r) =>
      r.addEventListener("change", () => (this._calRegion = r.value))
    );
    const num = (id) => {
      const v = root.querySelector(id)?.value;
      return v === "" || v === undefined ? null : parseInt(v, 10);
    };
    root.querySelector("#intdig")?.addEventListener("change", () => (this._cal.integer_digits = num("#intdig")));
    root.querySelector("#decdig")?.addEventListener("change", () => (this._cal.decimal_digits = num("#decdig") ?? 0));
    root.querySelector("#hint")?.addEventListener("change", (ev) => (this._cal.meter_id_hint = ev.target.value));
    root.querySelectorAll("img[data-open]").forEach((img) =>
      img.addEventListener("click", () => img.src && window.open(img.src, "_blank"))
    );

    root.querySelectorAll("[data-act]").forEach((btn) =>
      btn.addEventListener("click", () => {
        const id = btn.dataset.record;
        const val = () => root.querySelector(`input.val[data-record="${id}"]`)?.value?.trim();
        switch (btn.dataset.act) {
          case "confirm":
            return this._resolve(id, { value: val() || null });
          case "accept-meter":
            return this._resolve(id, { value: val() || null, accept_meter_id: true });
          case "reject":
            return this._resolve(id, { reject: true });
          case "reread":
            return this._reprocess(id, true);
          case "manual": {
            const v = root.querySelector("#manual").value.trim();
            return v ? this._manual(v) : this._say("Enter a reading first.", true);
          }
          case "meterid": {
            const v = root.querySelector("#meterid").value.trim();
            return v ? this._setMeterId(v) : this._say("Enter the new meter id.", true);
          }
          case "remind":
            return this._sendReminder();
          case "rotate":
            this._cal.rotation = parseInt(btn.dataset.deg, 10);
            this._cal.regions = { reading: null, meter_id: null };
            this._calImage = null;
            return this._render();
          case "clear-region":
            this._cal.regions = { ...this._cal.regions, [btn.dataset.region]: null };
            return this._render();
          case "save-cal":
            return this._saveCalibration();
          case "test-cal":
            return this._reprocess(this.profile.last_photo.id, false);
        }
      })
    );
  }
}

const STYLE = `
  :host { display:block; min-height:100vh; background:var(--primary-background-color); color:var(--primary-text-color); font-family:var(--paper-font-body1_-_font-family, sans-serif); }
  .top { display:flex; align-items:center; gap:16px; padding:16px 24px 0; flex-wrap:wrap; }
  h1 { font-size:24px; font-weight:400; margin:0; }
  h2 { font-size:18px; font-weight:500; margin:0 0 8px; }
  .tabs { display:flex; gap:4px; padding:12px 24px 0; }
  .tab { background:none; color:var(--primary-text-color); border:none; border-bottom:2px solid transparent; border-radius:0; padding:8px 12px; }
  .tab.active { border-bottom-color:var(--primary-color); color:var(--primary-color); }
  .content { padding:16px 24px 48px; max-width:960px; }
  .card { background:var(--card-background-color); border-radius:12px; padding:16px; margin-bottom:16px; box-shadow:var(--ha-card-box-shadow, 0 1px 3px rgba(0,0,0,.15)); }
  .stats { display:grid; grid-template-columns:repeat(auto-fit,minmax(180px,1fr)); gap:16px; }
  .big { font-size:28px; margin:4px 0; word-break:break-all; }
  .big.small { font-size:18px; }
  .sub { color:var(--secondary-text-color); font-size:13px; }
  .row { display:flex; gap:8px; align-items:center; flex-wrap:wrap; margin:8px 0; }
  .grow { flex:1; min-width:0; }
  input, select { font:inherit; padding:8px; border-radius:8px; border:1px solid var(--divider-color); background:var(--secondary-background-color, transparent); color:inherit; }
  label input { display:block; margin-top:4px; }
  label.grow input { width:100%; box-sizing:border-box; }
  button { font:inherit; cursor:pointer; padding:8px 14px; border-radius:8px; border:none; background:var(--primary-color); color:var(--text-primary-color, #fff); }
  button.flat { background:transparent; color:var(--primary-color); border:1px solid var(--divider-color); }
  button.danger { color:var(--error-color); }
  button.tiny { padding:2px 6px; font-size:12px; }
  button[disabled] { opacity:.5; cursor:default; }
  .upload { display:flex; align-items:center; justify-content:center; padding:28px; border:2px dashed var(--primary-color); border-radius:12px; cursor:pointer; font-size:18px; color:var(--primary-color); }
  .upload.disabled { opacity:.5; pointer-events:none; }
  .upload input { display:none; }
  .msg { padding:12px 16px; border-radius:8px; margin-bottom:16px; background:var(--success-color, #43a047); color:#fff; }
  .msg.err { background:var(--warning-color, #ffa000); }
  .pending { display:flex; gap:12px; padding:12px 0; border-top:1px solid var(--divider-color); }
  .thumb { width:120px; height:90px; object-fit:cover; border-radius:8px; background:var(--secondary-background-color); flex:none; }
  .thumb.small { width:64px; height:48px; cursor:pointer; }
  table { width:100%; border-collapse:collapse; }
  th, td { text-align:left; padding:6px 8px; border-bottom:1px solid var(--divider-color); vertical-align:middle; }
  td.num { font-variant-numeric:tabular-nums; }
  .st { padding:2px 8px; border-radius:10px; font-size:12px; background:var(--secondary-background-color); }
  .st.ok { background:#43a04733; } .st.rejected { opacity:.6; }
  .st.needs_review, .st.meter_mismatch, .st.ocr_failed, .st.awaiting_manual { background:#ffa00033; }
  .radio { display:flex; align-items:center; gap:6px; padding:6px 10px; border-radius:8px; border:2px solid var(--c); }
  .canvas-wrap { width:100%; overflow:auto; margin:8px 0; }
  canvas { max-width:100%; touch-action:none; cursor:crosshair; border-radius:8px; display:block; }
`;

customElements.define("gas-meter-reader-panel", GasMeterReaderPanel);
