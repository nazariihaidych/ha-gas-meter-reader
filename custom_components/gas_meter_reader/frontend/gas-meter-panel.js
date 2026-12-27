// Gas Meter Reader sidebar panel: add readings, review them, calibrate, help.
// Plain web component, no build step. Works on phones (Home Assistant app) and desktops.

const DOMAIN = "gas_meter_reader";
// Green and cyan: they stay visible on black and red drums.
const REGION_COLORS = { reading: "#00e676", meter_id: "#00b0ff" };
const DIVIDER = "#ffd600";
const REGION_LABELS = { reading: "Reading box", meter_id: "Meter id box" };
const STATUS_LABELS = {
  ok: "Saved",
  needs_review: "Check this reading",
  meter_mismatch: "Different meter?",
  ocr_failed: "Could not read",
  awaiting_manual: "Type the reading",
  rejected: "Rejected",
};
const PAGE_SIZE = 25; // readings per History page
const ENGINE_LABELS = { local: "Built-in, private", ai_task: "AI Task", manual: "Typed by hand" };

const esc = (v) =>
  String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

const fmtTime = (iso) => {
  if (!iso) return "—";
  const d = new Date(iso);
  return isNaN(d) ? iso : d.toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
};

const ago = (iso) => {
  if (!iso) return "";
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (isNaN(s)) return "";
  if (s < 90) return "just now";
  if (s < 5400) return `${Math.round(s / 60)} min ago`;
  if (s < 129600) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} days ago`;
};

const nowLocalInput = () => {
  const d = new Date();
  d.setMinutes(d.getMinutes() - d.getTimezoneOffset());
  return d.toISOString().slice(0, 16);
};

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
    this._cal = null; // working copy of the calibration
    this._calImage = null; // HTMLImageElement of the levelled photo
    this._calRegion = "reading";
    this._drawArmed = false; // the photo takes touches only while drawing a box
    this._zoomed = true; // show the area around the boxes instead of the whole photo
    this._drag = null;
    this._loaded = false;
    this._addMode = localStorage.getItem(`${DOMAIN}_add_mode`) || "photo";
    this._drafts = {}; // values typed into pending readings survive re-renders
    this._lightbox = null;
    this._editing = null; // id of a saved reading being corrected
    this._deleting = null; // id of a reading asking "delete?"
    this._page = 0; // History page, 0 = newest
    this._usage = null; // readings, photos and space, for the History tab
    this._narrow = false;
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
    const changed = Boolean(v) !== this._narrow;
    this._narrow = Boolean(v);
    if (changed && this._loaded) this._render();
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

  _decimals(p = this.profile) {
    const d = p?.calibration?.decimal_digits;
    return d === null || d === undefined ? 3 : d;
  }

  _fmt(v, p = this.profile) {
    return v === null || v === undefined ? "—" : Number(v).toFixed(this._decimals(p));
  }

  // An example in the format the reader expects, from the last reading if there is one.
  _example(p) {
    const ints = p.calibration?.integer_digits || 5;
    const dec = this._decimals(p);
    const v = p.last_reading?.value;
    if (v === null || v === undefined) return `${"0".repeat(Math.max(1, ints - 4))}1234${dec ? "." + "5678".slice(0, dec) : ""}`;
    const [i, f = ""] = Number(v).toFixed(dec).split(".");
    return i.padStart(ints, "0") + (dec ? "." + f : "");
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
        const pages = Math.max(1, Math.ceil((p.readings || 0) / PAGE_SIZE));
        if (this._page >= pages) this._page = pages - 1;
        this._history = await this._ws("history", { entry_id: p.entry_id, limit: PAGE_SIZE, offset: this._page * PAGE_SIZE });
        if (this._tab === "history") this._usage = await this._ws("usage", { entry_id: p.entry_id }).catch(() => null);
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
    this._scrollToMessage();
  }

  _scrollToMessage() {
    this.shadowRoot.querySelector(".msg")?.scrollIntoView({ behavior: "smooth", block: "center" });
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
      this._scrollToMessage();
    }
  }

  // ------------------------------------------------------------------ actions

  async _upload(file) {
    const p = this.profile;
    if (!file || !p) return;
    await this._run(async () => {
      this._message = { text: "Reading the photo… this takes a few seconds." };
      this._render();
      const body = new FormData();
      body.append("file", file, file.name || "meter.jpg");
      const resp = await this._hass.fetchWithAuth(`/api/${DOMAIN}/upload/${p.entry_id}`, { method: "POST", body });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.message || resp.statusText);
      const reasons = (data.reasons || []).join("; ");
      this._message =
        data.status === "ok"
          ? { text: `Saved: ${this._fmt(data.value)} m³.` }
          : { error: true, text: `${STATUS_LABELS[data.status] || data.status}: ${reasons || "see “Waiting for you” below."}` };
    });
  }

  async _resolve(recordId, opts, correcting = false) {
    const p = this.profile;
    await this._run(async () => {
      const r = await this._ws("resolve", { entry_id: p.entry_id, record_id: recordId, ...opts });
      delete this._drafts[recordId];
      delete this._drafts[`edit-${recordId}`];
      this._editing = null;
      let text = opts.reject ? "Reading rejected." : correcting ? "Reading corrected." : "Reading saved.";
      if (correcting && !opts.reject && r?.path) text += " The reader learns from your correction.";
      const energy = {
        scheduled: " The Energy dashboard will be corrected within about two hours, once Home Assistant has stored this hour's statistics.",
        unavailable: " The Energy statistics can't be corrected: the recorder isn't running.",
      }[r?.energy_fix];
      this._message = { text: text + (energy || "") };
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
          `Read ${ocr.raw_reading || "nothing"} → ${this._fmt(r.value)} m³` +
          (ocr.meter_id ? `, meter id ${ocr.meter_id}` : "") +
          `. ${STATUS_LABELS[r.status] || r.status}${r.reasons?.length ? ": " + r.reasons.join("; ") : ""}` +
          (ocr.notes ? ` (model notes: ${ocr.notes})` : "") +
          (commit ? "" : " (test only, not saved)"),
      };
    });
  }

  async _manual(value, takenAt) {
    const p = this.profile;
    await this._run(async () => {
      const data = { entry_id: p.entry_id, value };
      if (takenAt) data.taken_at = new Date(takenAt).toISOString();
      await this._ws("manual_reading", data);
      this._message = { text: "Reading saved." };
    });
  }

  async _setMeterId(meterId, sameModel) {
    const p = this.profile;
    await this._run(async () => {
      await this._ws("set_meter_id", { entry_id: p.entry_id, meter_id: meterId, same_model: sameModel });
      this._message = { text: `Meter changed to ${meterId}.` };
    });
  }

  async _sendReminder() {
    const p = this.profile;
    await this._run(async () => {
      await this._ws("send_reminder", { entry_id: p.entry_id });
      this._message = { text: "Test reminder sent." };
    });
  }

  async _learning(action) {
    const p = this.profile;
    await this._run(async () => {
      await this._ws("learning", { entry_id: p.entry_id, action });
      this._message = {
        text: { forget: "Learned digits deleted.", relearn: "Learned from past readings.", keep_calibration: "Calibration kept for the new meter." }[action],
      };
    });
  }

  async _saveCalibration() {
    const p = this.profile;
    const c = this._cal;
    if (!c.regions.reading) return this._say("Draw the reading box first (step 2).", true);
    if (p.engine === "local" && !c.integer_digits) return this._say("Set the number of black digits (step 2).", true);
    await this._run(async () => {
      await this._ws("save_calibration", {
        entry_id: p.entry_id,
        record_id: p.last_photo?.id || null,
        calibration: {
          rotation: c.rotation,
          tilt: c.tilt ?? 0,
          integer_digits: c.integer_digits || null,
          decimal_digits: c.decimal_digits ?? 0,
          meter_id_hint: c.meter_id_hint || "",
          regions: c.regions,
        },
      });
      this._cal = null; // reload from the server
      this._message = { text: "Calibration saved. Now confirm a few readings so it learns your digits." };
    });
  }

  _menu() {
    this.dispatchEvent(new Event("hass-toggle-menu", { bubbles: true, composed: true }));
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

  // Straighten the calibration photo: automatically (toTilt null) or to a given angle.
  // Boxes already drawn are moved so they stay on the same spot of the meter.
  async _level(toTilt) {
    const p = this.profile;
    const c = this._cal;
    if (!p?.last_photo || this._leveling) return;
    this._leveling = true;
    this._render();
    try {
      const data = {
        entry_id: p.entry_id,
        record_id: p.last_photo.id,
        rotation: c.rotation,
        from_tilt: c.tilt ?? 0,
        regions: c.regions,
      };
      if (toTilt !== null) data.to_tilt = toTilt;
      const r = await this._ws("level", data);
      c.tilt = r.tilt;
      c.regions = r.regions;
      this._calImage = null;
      if (toTilt === null) this._message = { text: `Photo straightened by ${r.tilt.toFixed(2)}°.` };
    } catch (err) {
      this._message = { error: true, text: err.message || String(err) };
    } finally {
      this._leveling = false;
      this._render();
    }
  }

  async _loadCalImage() {
    const p = this.profile;
    if (!p?.last_photo || this._calLoading) return;
    if (this._cal.tilt === null || this._cal.tilt === undefined) {
      // First time: straighten automatically, then load the levelled photo.
      if (this.isAdmin && !this._leveling) this._level(null);
      return;
    }
    this._calLoading = true;
    try {
      const resp = await this._hass.fetchWithAuth(
        `/api/${DOMAIN}/calibration_image/${p.entry_id}?rotation=${this._cal.rotation}&tilt=${this._cal.tilt ?? 0}&record_id=${p.last_photo.id}`
      );
      if (!resp.ok) return;
      const url = URL.createObjectURL(await resp.blob());
      const img = new Image();
      img.onload = () => {
        this._calImage = img;
        this._drawCanvas();
      };
      img.src = url;
    } finally {
      this._calLoading = false;
    }
  }

  _cellCount() {
    const c = this._cal;
    return (c.integer_digits || 0) + (c.decimal_digits || 0);
  }

  _drawDividers(ctx, x, y, w, h) {
    const n = this._cellCount();
    if (!this._cal.integer_digits || n < 2) return;
    for (let i = 1; i < n; i++) {
      const lx = Math.round(x + (w * i) / n) + 0.5;
      const comma = i === this._cal.integer_digits;
      for (const [color, width] of [["rgba(0,0,0,.85)", comma ? 5 : 4], [DIVIDER, comma ? 3 : 2]]) {
        ctx.strokeStyle = color;
        ctx.lineWidth = width;
        ctx.beginPath();
        ctx.moveTo(lx, y);
        ctx.lineTo(lx, y + h);
        ctx.stroke();
      }
    }
  }

  // Part of the photo shown, as fractions: around the boxes when zoomed in,
  // so they are big enough to draw on a phone; otherwise the whole photo.
  _view() {
    const img = this._calImage;
    const boxes = Object.values(this._cal.regions).filter(Boolean);
    if (!this._zoomed || !boxes.length || !img) return { x: 0, y: 0, w: 1, h: 1 };
    const x0 = Math.min(...boxes.map((r) => r.x)), x1 = Math.max(...boxes.map((r) => r.x + r.w));
    const y0 = Math.min(...boxes.map((r) => r.y)), y1 = Math.max(...boxes.map((r) => r.y + r.h));
    // Margin of 35% of the boxes' width on each side; keep the photo's aspect sensible.
    let w = Math.min(1, (x1 - x0) * 1.7);
    const aspect = img.naturalWidth / img.naturalHeight;
    let h = Math.min(1, Math.max((y1 - y0) + 0.1 * w * aspect, (w * aspect) / 1.6));
    const x = Math.min(Math.max(0, (x0 + x1) / 2 - w / 2), 1 - w);
    const y = Math.min(Math.max(0, (y0 + y1) / 2 - h / 2), 1 - h);
    return { x, y, w, h };
  }

  _drawCanvas() {
    const canvas = this.shadowRoot.querySelector("canvas#photo");
    if (!canvas) return;
    const img = this._calImage;
    if (!img) {
      this._loadCalImage();
      return;
    }
    const v = this._drag?.view || this._view();
    this._shownView = v;
    const sw = v.w * img.naturalWidth, sh = v.h * img.naturalHeight;
    const maxW = Math.min(canvas.parentElement.clientWidth || 800, 900);
    const scale = maxW / sw;
    canvas.width = Math.round(sw * scale);
    canvas.height = Math.round(sh * scale);
    const ctx = canvas.getContext("2d");
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(img, v.x * img.naturalWidth, v.y * img.naturalHeight, sw, sh, 0, 0, canvas.width, canvas.height);
    const regions = { ...this._cal.regions };
    if (this._drag?.rect) regions[this._calRegion] = this._drag.rect;
    for (const [key, r] of Object.entries(regions)) {
      if (!r) continue;
      const x = ((r.x - v.x) / v.w) * canvas.width, y = ((r.y - v.y) / v.h) * canvas.height;
      const w = (r.w / v.w) * canvas.width, h = (r.h / v.h) * canvas.height;
      ctx.fillStyle = REGION_COLORS[key] + "22";
      ctx.fillRect(x, y, w, h);
      if (key === "reading") this._drawDividers(ctx, x, y, w, h);
      ctx.lineWidth = 3;
      ctx.strokeStyle = REGION_COLORS[key];
      ctx.strokeRect(x, y, w, h);
      ctx.font = "bold 14px sans-serif";
      const label = REGION_LABELS[key];
      const ty = y > 22 ? y - 6 : y + h + 16;
      ctx.lineWidth = 3;
      ctx.strokeStyle = "rgba(0,0,0,.8)";
      ctx.strokeText(label, x + 2, ty);
      ctx.fillStyle = REGION_COLORS[key];
      ctx.fillText(label, x + 2, ty);
    }
    this._drawZoom();
  }

  // The reading box enlarged, with the dividers: the place to check that every
  // digit sits in the middle of its cell.
  _drawZoom() {
    const canvas = this.shadowRoot.querySelector("canvas#zoom");
    const r = this._drag?.rect && this._calRegion === "reading" ? this._drag.rect : this._cal.regions.reading;
    const img = this._calImage;
    if (!canvas) return;
    if (!img || !r) {
      canvas.style.display = "none";
      return;
    }
    canvas.style.display = "block";
    const sx = r.x * img.naturalWidth, sy = r.y * img.naturalHeight;
    const sw = Math.max(1, r.w * img.naturalWidth), sh = Math.max(1, r.h * img.naturalHeight);
    const W = Math.min(canvas.parentElement.clientWidth || 600, 900);
    const H = Math.max(40, Math.round((W * sh) / sw));
    canvas.width = W;
    canvas.height = H;
    const ctx = canvas.getContext("2d");
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(img, sx, sy, sw, sh, 0, 0, W, H);
    this._drawDividers(ctx, 0, 0, W, H);
    ctx.lineWidth = 3;
    ctx.strokeStyle = REGION_COLORS.reading;
    ctx.strokeRect(1.5, 1.5, W - 3, H - 3);
  }

  _bindCanvas() {
    const canvas = this.shadowRoot.querySelector("canvas#photo");
    if (!canvas) return;
    // Pointer position as fractions of the whole photo (the canvas may show a part).
    const pos = (ev) => {
      const b = canvas.getBoundingClientRect();
      const v = this._drag?.view || this._shownView || { x: 0, y: 0, w: 1, h: 1 };
      const fx = Math.min(1, Math.max(0, (ev.clientX - b.left) / b.width));
      const fy = Math.min(1, Math.max(0, (ev.clientY - b.top) / b.height));
      return { x: v.x + fx * v.w, y: v.y + fy * v.h };
    };
    canvas.addEventListener("pointerdown", (ev) => {
      if (!this._drawArmed) return;
      ev.preventDefault();
      canvas.setPointerCapture(ev.pointerId);
      // Keep the view still while drawing, even though the box changes.
      this._drag = { view: this._shownView, start: null, rect: null };
      this._drag.start = pos(ev);
    });
    canvas.addEventListener("pointermove", (ev) => {
      if (!this._drag) return;
      const a = this._drag.start, b = pos(ev);
      this._drag.rect = { x: Math.min(a.x, b.x), y: Math.min(a.y, b.y), w: Math.abs(a.x - b.x), h: Math.abs(a.y - b.y) };
      this._drawCanvas();
    });
    const end = () => {
      if (!this._drag) return;
      const rect = this._drag.rect;
      this._drag = null;
      if (rect && rect.w > 0.01 && rect.h > 0.005) {
        this._cal.regions = { ...this._cal.regions, [this._calRegion]: rect };
        this._drawArmed = false;
        this._render();
      } else {
        this._drawCanvas();
      }
    };
    canvas.addEventListener("pointerup", end);
    canvas.addEventListener("pointercancel", end);
  }

  // Fine-tune the selected box. Steps are a tenth of a drum across, a tenth of
  // the box height up and down: easy to hit with a finger, precise enough.
  _nudge(kind) {
    const key = this._calRegion;
    const r = this._cal.regions[key];
    if (!r) return;
    const n = key === "reading" ? Math.max(1, this._cellCount()) : 8;
    const sx = r.w / n / 10;
    const sy = r.h / 10;
    const out = { ...r };
    switch (kind) {
      case "left": out.x -= sx; break;
      case "right": out.x += sx; break;
      case "up": out.y -= sy; break;
      case "down": out.y += sy; break;
      case "wider": out.w += sx * 2; break;
      case "narrower": out.w = Math.max(0.01, out.w - sx * 2); break;
      case "taller": out.y -= sy / 2; out.h += sy; break;
      case "shorter": out.y += sy / 2; out.h = Math.max(0.005, out.h - sy); break;
    }
    out.x = Math.min(Math.max(0, out.x), 1 - out.w);
    out.y = Math.min(Math.max(0, out.y), 1 - out.h);
    out.w = Math.min(out.w, 1 - out.x);
    out.h = Math.min(out.h, 1 - out.y);
    this._cal.regions = { ...this._cal.regions, [key]: out };
    this._drawCanvas();
  }

  // ------------------------------------------------------------------- render

  _render() {
    const p = this.profile;
    const busy = this._busy ? "disabled" : "";
    const scrollY = this.shadowRoot.querySelector(".content")?.scrollTop;
    const msg = this._message
      ? `<div class="msg ${this._message.error ? "err" : ""}"><span>${esc(this._message.text)}</span><button class="icon" data-act="close-msg" aria-label="Close">✕</button></div>`
      : "";

    let body;
    if (this._tab === "help") {
      body = this._renderHelp(p);
    } else if (!p) {
      body = `<div class="card"><h2>No gas meter yet</h2><p>Add one in <b>Settings → Devices &amp; services → Add integration → Gas Meter Reader</b>. See <a href="#" data-tab="help">Help</a>.</p></div>`;
    } else if (this._tab === "calibrate" && this.isAdmin) {
      body = this._renderCalibration(p, busy);
    } else if (this._tab === "history") {
      body = this._renderHistory(p);
    } else {
      body = this._renderHome(p, busy);
    }

    const select =
      this._profiles.length > 1
        ? `<select id="profile" aria-label="Meter">${this._profiles
            .map((x) => `<option value="${esc(x.entry_id)}" ${x.entry_id === p?.entry_id ? "selected" : ""}>${esc(x.name)}</option>`)
            .join("")}</select>`
        : "";

    const tabNames = { home: "Meter", history: "History", calibrate: "Calibrate", help: "Help" };
    const tabs = ["home", "history", ...(this.isAdmin ? ["calibrate"] : []), "help"]
      .map((t) => `<button class="tab ${t === this._tab ? "active" : ""}" data-tab="${t}">${tabNames[t]}</button>`)
      .join("");

    this.shadowRoot.innerHTML = `
      <style>${STYLE}</style>
      <div class="appbar">
        ${this._narrow ? `<button class="icon menu" data-act="menu" aria-label="Menu">☰</button>` : ""}
        <div class="title">Gas meter${p && this._profiles.length === 1 ? `<span class="sub"> · ${esc(p.name)}</span>` : ""}</div>
        ${select}
      </div>
      <nav class="tabs">${tabs}</nav>
      <div class="content">${msg}${body}</div>
      ${this._lightbox ? `<div class="lightbox" data-act="close-lightbox"><img src="${esc(this._lightbox)}" alt="meter photo"><button class="icon close" aria-label="Close">✕</button></div>` : ""}`;
    this._bind();
    this._fillThumbs();
    if (scrollY) this.shadowRoot.querySelector(".content").scrollTop = scrollY;
    if (this._tab === "calibrate") {
      this._drawCanvas();
      this._bindCanvas();
    }
  }

  // Getting started: what is left before readings are saved on their own.
  _renderSetup(p) {
    if (p.engine !== "local") return "";
    const learned = Object.values(p.local?.digits_learned || {}).filter(Boolean).length;
    const steps = [
      { done: Boolean(p.last_photo), text: "Take the first photo of the meter", hint: "Use “Take a photo” below." },
      {
        done: Boolean(p.local?.calibrated),
        text: "Calibrate: show where the digits are",
        hint: this.isAdmin ? `<a href="#" data-tab="calibrate">Open Calibrate</a>` : "Ask an administrator to calibrate.",
      },
      {
        done: learned === 10,
        text: `Confirm readings until it knows every digit (${learned}/10)`,
        hint: "Every new photo waits for you to confirm or correct it until then.",
      },
    ];
    if (steps.every((s) => s.done)) return "";
    return `
      <div class="card setup">
        <h2>Getting started</h2>
        <ol class="steps">${steps
          .map((s) => `<li class="${s.done ? "done" : ""}"><span class="dot">${s.done ? "✓" : ""}</span><div><div>${s.text}</div>${s.done ? "" : `<div class="sub">${s.hint}</div>`}</div></li>`)
          .join("")}</ol>
        <a href="#" data-tab="help" class="sub">How it works</a>
      </div>`;
  }

  _renderHome(p, busy) {
    const last = p.last_reading;
    const example = this._example(p);
    const pending = p.pending
      .map((r) => {
        const mismatch = r.status === "meter_mismatch";
        // Changing the meter is for admins; others can still confirm, correct or reject.
        const maybeNewMeter = this.isAdmin && (mismatch || r.status === "needs_review");
        const draft = this._drafts[r.id] ?? (r.value === null || r.value === undefined ? "" : this._fmt(r.value, p));
        return `
        <div class="pending">
          ${r.path ? `<img class="photo" data-record="${esc(r.id)}" data-open="1" alt="meter photo">` : ""}
          <div class="pending-body">
            <div class="row between"><span class="chip warn">${esc(STATUS_LABELS[r.status] || r.status)}</span><span class="sub">${esc(fmtTime(r.taken_at))}</span></div>
            ${r.reasons?.length ? `<ul class="reasons">${r.reasons.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}
            ${mismatch && !this.isAdmin ? `<p class="sub">If the meter was replaced, ask an administrator to change it.</p>` : ""}
            <label class="field">Reading on the photo, m³
              <input class="val big-input" data-record="${esc(r.id)}" inputmode="decimal" autocomplete="off" placeholder="${esc(example)}" value="${esc(draft)}">
            </label>
            <div class="actions">
              <button class="primary" data-act="confirm" data-record="${esc(r.id)}" ${busy}>Confirm</button>
              ${r.path ? `<button class="flat" data-act="reread" data-record="${esc(r.id)}" ${busy}>Read again</button>` : ""}
              <button class="flat danger" data-act="reject" data-record="${esc(r.id)}" ${busy}>Reject</button>
            </div>
            ${mismatch && this.isAdmin ? `<button class="flat wide" data-act="accept-meter" data-record="${esc(r.id)}" ${busy}>The meter was replaced: new meter ${esc(r.detected_meter_id)}</button>` : ""}
            ${maybeNewMeter && !r.detected_meter_id ? `
            <details class="more">
              <summary>The meter was replaced?</summary>
              <label class="field">New meter id<input class="newmeter" data-record="${esc(r.id)}" autocomplete="off"></label>
              <div class="actions">
                <button class="flat" data-act="new-meter" data-same="1" data-record="${esc(r.id)}" ${busy}>Same model</button>
                <button class="flat" data-act="new-meter" data-same="0" data-record="${esc(r.id)}" ${busy}>Different model</button>
              </div>
            </details>` : ""}
          </div>
        </div>`;
      })
      .join("");

    const reminder = p.reminder.enabled
      ? `Next reminder ${esc(fmtTime(p.reminder.next_due) === "—" ? "now" : fmtTime(p.reminder.next_due))}, then every ${esc(p.reminder.interval_days)} days`
      : "Reminders are off";

    return `
      ${this._fitBanner(p, busy)}
      ${this._recalibrateBanner(p, busy)}
      ${this._renderSetup(p)}
      <div class="card hero">
        <div class="sub">Last reading</div>
        <div class="value">${this._fmt(last?.value, p)}<small> m³</small></div>
        <div class="sub">${last ? `${esc(fmtTime(last.taken_at))} · ${esc(ago(last.taken_at))}` : "No reading yet"}</div>
        ${last && this._editing !== last.id ? `<button class="flat small-btn" data-act="edit" data-record="${esc(last.id)}">✎ Wrong? Correct it</button>` : ""}
        ${last && this._editing === last.id ? this._editor(last, p, busy) : ""}
        <div class="chips">
          <span class="chip">Meter ${esc(p.meter_id || "—")}</span>
          <span class="chip">${esc(ENGINE_LABELS[p.engine] || p.engine)}</span>
          <span class="chip">🔔 ${reminder}</span>
        </div>
      </div>

      ${pending ? `<div class="card"><h2>Waiting for you <span class="count">${p.pending.length}</span></h2>${pending}</div>` : ""}

      <div class="card">
        <h2>Add a reading</h2>
        <div class="seg" role="tablist">
          <button class="${this._addMode === "photo" ? "on" : ""}" data-mode="photo">📷 Photo</button>
          <button class="${this._addMode === "digits" ? "on" : ""}" data-mode="digits">⌨️ Type digits</button>
        </div>
        ${this._addMode === "photo" ? `
        <div class="upload-row">
          <label class="upload ${busy ? "disabled" : ""}">
            <input type="file" class="file" accept="image/*" capture="environment" ${busy}>
            <span>${this._busy ? "Working…" : "📷 Take a photo"}</span>
          </label>
          <label class="upload secondary ${busy ? "disabled" : ""}">
            <input type="file" class="file" accept="image/jpeg,image/png,image/webp,image/heic" ${busy}>
            <span>🖼️ Choose from gallery</span>
          </label>
        </div>
        <p class="sub">${this._photoHint(p)}</p>
        <details class="more">
          <summary>Tips for a good photo</summary>
          <ul>
            <li>Hold the phone straight in front of the counter, not from the side.</li>
            <li>Fill about half the screen with the meter face. Closer or further works too, but the digits must be sharp.</li>
            <li>Avoid glare on the glass: tilt the phone a little or switch the flash off.</li>
            <li>Tap the digits on the screen to focus before you shoot.</li>
          </ul>
        </details>` : `
        <label class="field">Reading, m³
          <input id="manual" class="big-input" inputmode="decimal" placeholder="${esc(example)}" autocomplete="off">
        </label>
        <p class="sub">Black digits, then a dot or comma, then all the red digits, e.g. <b>${esc(example)}</b>. No photo is stored.</p>
        <label class="field">Taken at<input id="manual-time" type="datetime-local" value="${nowLocalInput()}"></label>
        <div class="actions"><button class="primary" data-act="manual" ${busy}>Save reading</button></div>`}
      </div>

      ${this.isAdmin ? `
      <details class="card more">
        <summary><h2>Meter · Photos · Reminders</h2></summary>
        <p class="sub">Enter the new meter's id. Earlier readings stay with the old meter. If the new meter looks different, untick “Same model”: the built-in reader then forgets the learned digits and you calibrate again.</p>
        <label class="field">New meter id<input id="meterid" autocomplete="off"></label>
        <label class="check"><input type="checkbox" id="samemodel" checked> Same model as before</label>
        <div class="actions">
          <button data-act="meterid" ${busy}>Change meter</button>
          <button class="flat" data-act="remind" ${busy}>Send a test reminder</button>
        </div>
        <p class="sub">Reminders and other settings: Settings → Devices &amp; services → Gas Meter Reader → Configure.</p>
        <h3>Photo folder</h3>
        <p class="sub">Photos are saved in <b>${esc(p.storage_dir)}</b>/YYYY/YYYY-MM/YYYY-MM-DD. Photos dropped in ${esc(p.inbox)} are read automatically.</p>
        ${this._storageForm(p, busy)}
      </details>` : ""}`;
  }

  // Where photos are kept: a media folder (picked) plus a subfolder, or any path.
  _storageForm(p, busy) {
    const media = Object.entries(p.media_dirs || {});
    const root = p.storage_root || "";
    const base = media.map(([, dir]) => dir).filter((dir) => root === dir || root.startsWith(dir.replace(/\/$/, "") + "/")).sort((a, b) => b.length - a.length)[0];
    const sub = this._drafts["storage-sub"] ?? (base !== undefined ? root.slice(base.length).replace(/^\//, "") : "");
    const chosen = this._drafts["storage-base"] ?? (base !== undefined ? base : "other");
    const other = this._drafts["storage-other"] ?? (base === undefined ? root : "");
    return `
      <label class="field">Media folder
        <select id="storage-base">
          ${media.map(([key, dir]) => `<option value="${esc(dir)}" ${chosen === dir ? "selected" : ""}>${esc(key)}: ${esc(dir)}</option>`).join("")}
          <option value="other" ${chosen === "other" ? "selected" : ""}>Another folder (full path)</option>
        </select>
      </label>
      ${chosen === "other"
        ? `<label class="field">Folder<input id="storage-other" autocomplete="off" placeholder="/share/gas" value="${esc(other)}"></label>
           <p class="sub">Must be listed in <code>allowlist_external_dirs</code>. Photos there don't show in Media, and the AI Task can't read them.</p>`
        : `<label class="field">Subfolder<input id="storage-sub" autocomplete="off" placeholder="gas_meter_reader" value="${esc(sub)}"></label>`}
      <p class="sub">A NAS works too: add it under Settings → System → Storage → Network storage with usage <b>Media</b>, then choose it here. Existing photos are moved to the new folder.</p>
      <div class="actions"><button data-act="storage" ${busy}>Move photos here</button></div>`;
  }

  // Correct or reject a reading that was already saved.
  _editor(r, p, busy) {
    const key = `edit-${r.id}`;
    const draft = this._drafts[key] ?? this._fmt(r.value, p);
    return `
      <div class="editor">
        ${r.path ? `<img class="photo wide-photo" data-record="${esc(r.id)}" data-open="1" alt="meter photo">` : ""}
        <label class="field">Correct reading, m³
          <input class="edit-val big-input" data-record="${esc(r.id)}" inputmode="decimal" autocomplete="off" value="${esc(draft)}">
        </label>
        <p class="sub">Type what the counter shows: black digits, a dot or comma, then all red digits, e.g. <b>${esc(this._example(p))}</b>.</p>
        <div class="actions">
          <button class="primary" data-act="save-edit" data-record="${esc(r.id)}" ${busy}>Save correction</button>
          <button class="flat" data-act="cancel-edit" ${busy}>Cancel</button>
          <button class="flat danger" data-act="reject-saved" data-record="${esc(r.id)}" ${busy}>Reject this reading</button>
        </div>
      </div>`;
  }

  _fitBanner(p, busy) {
    if (!p.local?.fit_warning) return "";
    return `
      <div class="card warn">
        <h2>Check the calibration</h2>
        <p>The built-in reader can't learn from your confirmed readings: the digits it learned don't match what you confirm. Usually the reading box doesn't fit the drums (a yellow divider cuts through a digit), or the number of black or red digits is wrong.</p>
        ${this._tab !== "calibrate" && this.isAdmin ? `<div class="actions"><button data-act="go-calibrate" ${busy}>Open Calibrate</button></div>` : ""}
      </div>`;
  }

  _recalibrateBanner(p, busy) {
    if (!p.local?.recalibrate || !this.isAdmin) return "";
    const old = p.local.calibrated_for;
    const haveNewPhoto = p.last_photo && p.last_photo.meter_id === p.meter_id;
    return `
      <div class="card warn">
        <h2>New meter ${esc(p.meter_id)}: calibrate again</h2>
        <p>The built-in reader is still calibrated for meter ${esc(old)}.${haveNewPhoto ? "" : " Take a photo of the new meter first."}</p>
        <div class="actions">
          ${haveNewPhoto ? `<button data-act="go-calibrate" ${busy}>Calibrate on the latest photo</button>` : ""}
          <button class="flat" data-act="keep-cal" ${busy}>Same model, same place: keep it</button>
        </div>
      </div>`;
  }

  _photoHint(p) {
    if (p.engine === "manual") return "Manual mode: the photo is stored and you type the reading.";
    if (p.engine === "ai_task") return p.ai_task_entity ? "The photo is read by your AI Task integration." : "No AI Task entity is set, so you will type the reading.";
    if (!p.local?.calibrated) return "After the first photo, open Calibrate to show where the digits are.";
    const missing = Object.entries(p.local.digits_learned).filter(([, c]) => !c).map(([d]) => d);
    return missing.length
      ? `Still learning: it hasn't seen ${missing.join(", ")} yet, so readings wait for you to confirm.`
      : "Read here on Home Assistant; the photo never leaves it.";
  }

  _renderHistory(p) {
    if (!this._history.length) return `<div class="card">No readings yet.</div>`;
    const busy = this._busy ? "disabled" : "";
    const rows = this._history
      .map(
        (r) => `
        <div class="hist">
          ${r.path ? `<img class="thumb" data-record="${esc(r.id)}" data-open="1" alt="">` : `<div class="thumb none">⌨️</div>`}
          <div class="hist-main">
            <div class="hist-value">${this._fmt(r.value, p)} <small>m³</small>${r.manual ? ` <span class="sub">typed</span>` : ""}</div>
            <div class="sub">${esc(fmtTime(r.taken_at))} · meter ${esc(r.meter_id)}${r.detected_meter_id && r.detected_meter_id !== r.meter_id ? ` (photo: ${esc(r.detected_meter_id)})` : ""}</div>
          </div>
          <div class="hist-side">
            <span class="chip ${r.status === "ok" ? "ok" : r.status === "rejected" ? "" : "warn"}">${esc(STATUS_LABELS[r.status] || r.status)}</span>
            ${r.status === "ok" && this._editing !== r.id ? `<button class="flat small-btn" data-act="edit" data-record="${esc(r.id)}">✎ Correct</button>` : ""}
            ${this.isAdmin && this._deleting !== r.id ? `<button class="flat small-btn danger" data-act="ask-delete" data-record="${esc(r.id)}" aria-label="Delete">🗑 Delete</button>` : ""}
          </div>
        </div>
        ${this._editing === r.id ? this._editor(r, p, busy) : ""}
        ${this._deleting === r.id ? `
          <div class="editor">
            <p><b>Delete this reading from History?</b>${r.status === "ok" ? " The sensor goes back to the reading before it, and the Energy statistics are corrected." : ""} This can't be undone.</p>
            ${r.path ? `<label class="check"><input type="checkbox" id="delete-photo" checked> Also delete the photo file</label>` : ""}
            ${r.status === "ok" && r.path ? `<p class="sub">If the reader read it wrongly, correct it first so the reader unlearns the mistake, then delete it.</p>` : ""}
            <div class="actions">
              <button class="danger-fill" data-act="delete" data-record="${esc(r.id)}" ${busy}>Delete</button>
              <button class="flat" data-act="cancel-delete" ${busy}>Cancel</button>
            </div>
          </div>` : ""}`
      )
      .join("");
    const pager = this._pager(p, busy);
    return `<div class="card"><h2>Readings</h2>${this._usageNote()}${pager}${rows}${pager}</div>`;
  }

  // ‹ 1 … 4 5 6 … 20 ›, sized for a phone.
  _pager(p, busy) {
    const pages = Math.ceil((p.readings || 0) / PAGE_SIZE);
    if (pages <= 1) return "";
    const cur = this._page;
    const show = [...new Set([0, cur - 1, cur, cur + 1, pages - 1])].filter((i) => i >= 0 && i < pages).sort((a, b) => a - b);
    const items = [];
    show.forEach((i, k) => {
      if (k && i - show[k - 1] > 1) items.push(`<span class="gap">…</span>`);
      items.push(`<button class="${i === cur ? "primary" : "flat"}" data-page="${i}" ${i === cur ? 'aria-current="page"' : ""} ${busy}>${i + 1}</button>`);
    });
    return `<nav class="pager" aria-label="Pages">
      <button class="flat" data-page="${cur - 1}" aria-label="Newer" ${cur === 0 ? "disabled" : busy}>‹</button>
      ${items.join("")}
      <button class="flat" data-page="${cur + 1}" aria-label="Older" ${cur >= pages - 1 ? "disabled" : busy}>›</button>
    </nav>`;
  }

  async _loadUsage() {
    this._usage = await this._ws("usage", { entry_id: this.profile.entry_id }).catch(() => null);
    if (this._tab === "history") this._render();
  }

  // How much is kept, with a hint when it gets large.
  _usageNote() {
    const u = this._usage;
    if (!u) return "";
    const mb = (b) => (b >= 1e9 ? `${(b / 1e9).toFixed(1)} GB` : `${Math.max(0.1, b / 1e6).toFixed(1)} MB`);
    const big = u.photo_bytes > 2e9 || u.readings > 5000;
    return `<p class="sub">${u.readings} reading${u.readings === 1 ? "" : "s"} · ${u.photos} photo${u.photos === 1 ? "" : "s"}, ${mb(u.photo_bytes)} in ${esc(u.storage_dir)} · history data ${mb(u.data_bytes)}</p>
      ${big ? `<p class="usage-warn">That's a lot. Nothing is deleted automatically: delete readings you don't need${this.isAdmin ? ", or move the photos to a NAS under Meter · Photos · Reminders" : ""}.</p>` : ""}`;
  }

  _renderCalibration(p, busy) {
    const c = this._cal;
    if (!p.last_photo)
      return `<div class="card"><h2>Take a photo first</h2><p>Calibration is drawn on a photo of the meter. Go to <a href="#" data-tab="home">Meter</a> and take one.</p></div>`;
    const n = this._cellCount();
    const regionSeg = Object.keys(REGION_LABELS)
      .map((k) => `<button class="${k === this._calRegion ? "on" : ""}" data-act="pick-region" data-region="${k}" style="--c:${REGION_COLORS[k]}"><span class="swatch"></span>${REGION_LABELS[k]}${c.regions[k] ? " ✓" : ""}</button>`)
      .join("");
    const sel = c.regions[this._calRegion];
    const nudges = sel
      ? `<div class="nudge">
          <div class="pad">
            <span></span><button class="flat" data-nudge="up" aria-label="Move up">▲</button><span></span>
            <button class="flat" data-nudge="left" aria-label="Move left">◀</button><span class="sub center">move</span><button class="flat" data-nudge="right" aria-label="Move right">▶</button>
            <span></span><button class="flat" data-nudge="down" aria-label="Move down">▼</button><span></span>
          </div>
          <div class="pad two">
            <button class="flat" data-nudge="narrower">− width</button><button class="flat" data-nudge="wider">+ width</button>
            <button class="flat" data-nudge="shorter">− height</button><button class="flat" data-nudge="taller">+ height</button>
          </div>
        </div>`
      : "";
    return `
      ${this._fitBanner(p, busy)}
      ${p.local?.recalibrate && p.last_photo?.meter_id !== p.meter_id
        ? `<div class="card warn">The latest photo shows the old meter ${esc(p.last_photo?.meter_id)}. Take a photo of the new meter ${esc(p.meter_id)} first, then calibrate on it.</div>`
        : ""}

      <div class="card">
        <h2><span class="num">1</span> Straighten the photo</h2>
        <p class="sub">Calibrating on your latest photo (${esc(fmtTime(p.last_photo.taken_at))}). If it is blurry or taken from the side, take a better one first. It becomes the reference that later photos are lined up with.</p>
        <div class="row">
          <span>Tilt</span>
          <input type="range" id="tilt" min="-15" max="15" step="0.25" value="${c.tilt ?? 0}" ${this._leveling ? "disabled" : ""}>
          <span id="tilt-val" class="mono">${(c.tilt ?? 0).toFixed(2)}°</span>
        </div>
        <div class="actions">
          <button class="flat" data-act="auto-tilt" ${busy || this._leveling ? "disabled" : ""}>${this._leveling ? "Straightening…" : "Straighten automatically"}</button>
          <button class="flat" data-act="rotate" ${busy}>Rotate 90°</button>
        </div>
        <p class="sub">The row of digits must be level. Rotating clears the boxes.</p>
      </div>

      <div class="card">
        <h2><span class="num">2</span> Mark the counter</h2>
        <div class="row">
          <label class="field small">Black digits<input id="intdig" type="number" inputmode="numeric" min="1" max="12" value="${c.integer_digits ?? ""}" placeholder="e.g. 5"></label>
          <label class="field small">Red digits<input id="decdig" type="number" inputmode="numeric" min="0" max="4" value="${c.decimal_digits ?? 3}"></label>
        </div>
        <p class="sub">Count the drums: black ones are whole m³, red ones come after the comma. Leave out a last wheel that has no digits, only marks or a reflector.</p>
        <div class="seg regions">${regionSeg}</div>
        <div class="actions">
          <button class="${this._drawArmed ? "" : "primary"}" data-act="arm-draw">${this._drawArmed ? "Drag on the photo… (tap to cancel)" : `✏️ Draw the ${REGION_LABELS[this._calRegion].toLowerCase()}`}</button>
          ${sel ? `<button class="flat danger" data-act="clear-region" data-region="${this._calRegion}">Clear</button>` : ""}
        </div>
        <p class="sub">${this._calRegion === "reading"
          ? "Draw the reading box tightly around the black and red digit drums, from the left edge of the first drum to the right edge of the last one."
          : "Optional: draw the meter id box around the serial number, so a replaced meter is noticed."}</p>
        <div class="canvas-wrap ${this._drawArmed ? "armed" : ""}"><canvas id="photo"></canvas></div>
        ${Object.values(c.regions).some(Boolean)
          ? `<button class="flat small-btn" data-act="toggle-zoom">${this._zoomed ? "🔍 Show the whole photo" : "🔍 Zoom to the counter"}</button>`
          : ""}
        ${sel ? nudges : ""}
        <h3>Check the digits</h3>
        <canvas id="zoom"></canvas>
        <p class="sub">${c.regions.reading
          ? n > 1 && c.integer_digits
            ? "Every digit should sit in the middle of its cell, with the <b class=\"yellow\">yellow lines</b> in the gaps between drums. If not, use the move and width buttons above."
            : "Enter the number of black and red digits above to see the yellow lines between drums."
          : "Draw the reading box to see the digits here, enlarged."}</p>
        ${p.local && !p.local.box_fit_ok ? `
        <div class="card warn inner">
          <b>The saved boxes don't fit the drums well</b>: only ${Math.round((p.local.box_fit ?? 0) * 100)}% of each digit is in the middle of its cell (over 80% when they fit). Adjust the box or the digit counts and save again.
        </div>` : ""}
      </div>

      <div class="card">
        <h2><span class="num">3</span> Save and test</h2>
        ${p.engine === "ai_task" ? `
        <label class="field">Where the meter id is printed (hint for the AI)
          <input id="hint" value="${esc(c.meter_id_hint || "")}" placeholder="e.g. 8 digits after № under the counter"></label>` : ""}
        <div class="actions">
          <button class="primary" data-act="save-cal" ${busy}>Save calibration</button>
          <button class="flat" data-act="test-cal" ${busy}>Test on the latest photo</button>
        </div>
        <p class="sub">Test reads the latest photo with the <b>saved</b> calibration and doesn't store anything.</p>
      </div>

      ${p.engine === "local" ? `
      <div class="card">
        <h2>What it has learned</h2>
        <p class="sub">Samples per digit, from the readings you confirmed. Until every digit has been seen, readings wait for you.</p>
        <div class="digits">${Object.entries(p.local.digits_learned).map(([d, k]) => `<span class="${k ? "" : "missing"}"><b>${d}</b>${k}</span>`).join("")}</div>
        <div class="actions">
          <button class="flat" data-act="relearn" ${busy}>Learn from past readings</button>
          <button class="flat danger" data-act="forget" ${busy}>Forget learned digits</button>
        </div>
        <p class="sub">Meter id check: ${
          p.local.meter_reference === p.meter_id
            ? `compares the serial number area with meter ${esc(p.local.meter_reference)}.`
            : p.local.meter_reference
              ? `off until you calibrate on a photo of meter ${esc(p.meter_id)}.`
              : "draw the meter id box to notice a replaced meter."
        }</p>
      </div>` : ""}`;
  }

  _renderHelp(p) {
    const ex = p ? this._example(p) : "07056.22";
    const s = (title, body, open = false) => `<details class="card help" ${open ? "open" : ""}><summary><h2>${title}</h2></summary>${body}</details>`;
    return `
      ${s("How it works", `
        <p>Your gas meter has no smart module, so you photograph it, or type the digits, and Home Assistant gets a gas sensor in m³ that works in the Energy dashboard.</p>
        <p>With the <b>built-in reader</b> the photo is read on your Home Assistant and never leaves it. It lines each photo up with a calibration photo, cuts out every drum and compares it with the digits it has learned from the readings you confirmed. At first every reading waits for you; once it has seen all ten digits, clear readings are saved on their own.</p>`, true)}
      ${s("First setup (5 minutes)", `
        <ol>
          <li><b>Take a photo</b> on the Meter page: straight in front of the counter, digits sharp.</li>
          <li><b>Calibrate</b> (administrators): straighten the photo, enter how many black and red digits the counter has, draw the reading box around the drums, check that each digit sits between the yellow lines, and save.</li>
          <li><b>Type the reading</b> of that first photo and press <b>Confirm</b>.</li>
          <li>Over the next readings, <b>confirm or correct</b> what it read. It learns from each one. The Getting started card shows how many digits it knows.</li>
        </ol>`)}
      ${s("Taking photos", `
        <ul>
          <li>Hold the phone straight in front of the counter. Small tilts are fine.</li>
          <li>Distance can vary: it finds the counter from about three times further to more than twice as close as the calibration photo. The digits must be sharp, so don't go too far.</li>
          <li>Avoid glare on the glass and strong shadows. Tap the digits to focus.</li>
          <li>Use the same meter face: if the counter is covered or out of the photo, it can't be read.</li>
        </ul>`)}
      ${s("Typing a reading", `
        <p>Type the black digits, then a dot or comma, then <b>all</b> red digits: <b>${esc(ex)}</b>.</p>
        <ul>
          <li>The dot or comma before the red digits is required: without it the red digits count as whole m³.</li>
          <li>Type every red digit you set in Calibrate, including zeros at the end (7056.20, not 7056.2).</li>
          <li>Leading zeros are optional. No units, no spaces between thousands.</li>
          <li>If a drum is between two digits, type the lower one, the digit that is rolling away.</li>
        </ul>`)}
      ${s("Readings waiting for you", `
        <p>A reading waits on the Meter page when:</p>
        <ul>
          <li>the reader hasn't seen every digit yet, or a drum is unclear;</li>
          <li>it is lower than the previous reading, or rises faster than the daily limit in the settings;</li>
          <li>the meter id on the photo is different (a replaced meter?).</li>
        </ul>
        <p><b>Confirm</b> saves it (correct the number first if needed), <b>Read again</b> reads the photo once more, <b>Reject</b> discards it. Confirmed readings teach the built-in reader.</p>`)}
      ${s("Deleting readings", `
        <p>Nothing is deleted automatically. History shows how many readings and photos there are and how much space they take.</p>
        <ul>
          <li>Administrators press <b>🗑 Delete</b> on a reading. It asks first; untick <b>Also delete the photo file</b> to keep the photo.</li>
          <li>Deleting a saved reading takes it out of the sensor and the Energy dashboard, like rejecting it.</li>
          <li>If it was a misread, correct it first so the reader unlearns the mistake, then delete it. <b>Reject</b> instead keeps it in History, marked Rejected.</li>
        </ul>`)}
      ${s("Where photos are kept", `
        <p>Photos are filed as <i>photo folder / house id / YYYY / YYYY-MM / YYYY-MM-DD</i>, named with the time and meter id. The photo folder is <b>/media/gas_meter_reader</b> unless you change it.</p>
        <ul>
          <li>Administrators change it under <b>Meter · Photos · Reminders → Photo folder</b> on the Meter page: pick a media folder and a subfolder. Existing photos are moved there, and History keeps working.</li>
          <li>For a NAS, add it first under Settings → System → Storage → Network storage, with usage <b>Media</b>. It then appears in the list.</li>
          <li>Another folder works if it is listed in <code>allowlist_external_dirs</code>, but its photos don't show in Media and the AI Task can't read them.</li>
        </ul>`)}
      ${s("A saved reading is wrong", `
        <p>Press <b>✎ Correct</b> next to the reading in History, or <b>Wrong? Correct it</b> under the last reading, type what the counter shows and save. <b>Reject this reading</b> removes it; the sensor goes back to the reading before it.</p>
        <ul>
          <li>The built-in reader learns the digits you corrected and forgets what it wrongly learned from that photo, so it doesn't repeat the mistake. A correction teaches at most three drums; more than that is more likely a typo.</li>
          <li>The Energy dashboard is corrected too: the extra gas counted while the wrong value was shown is taken out, so no false bars remain. This happens within about two hours, once Home Assistant has stored the statistics of that hour.</li>
          <li>If the wrong value differed by more than 10%, Home Assistant counted it as a meter reset; you get a notification to fix the statistics by hand in Developer tools → Statistics.</li>
        </ul>`)}
      ${s("Calibration tips", `
        <ul>
          <li><b>Yellow lines</b> divide the reading box into one cell per drum. Each digit must sit in the middle of its cell.</li>
          <li>On a phone, draw roughly, then use <b>move</b> and <b>width</b> to fine-tune while watching the enlarged digits under the photo.</li>
          <li>Leave out a last wheel that has only marks or a mirror (on Mesura AG4: 5 black + 2 red).</li>
          <li>Calibrate on a sharp photo taken from your usual spot: it is the reference for all later photos.</li>
          <li>If you get a <b>Check the calibration</b> warning, the box doesn't fit the drums or the digit count is wrong. Fix it and save: it learns again from your confirmed photos.</li>
        </ul>`)}
      ${s("When the meter is replaced", `
        <p>When a photo shows a different meter id, the reading waits with a button for the new meter. You can also change it under <b>Meter · Photos · Reminders</b> on the Meter page (administrators).</p>
        <ul>
          <li><b>Same model</b> mounted in the same place: the calibration and learned digits are kept.</li>
          <li><b>Different model</b>: learned digits are forgotten; take a photo of the new meter and calibrate again.</li>
        </ul>`)}
      ${s("Reminders, sensors and the Energy dashboard", `
        <ul>
          <li>Reminders: Settings → Devices &amp; services → Gas Meter Reader → Configure: how often, at what time, and to which notify services (e.g. your phone).</li>
          <li>Sensors: reading (m³), meter id, last photo time and status, plus an image of the last photo.</li>
          <li>Energy: Settings → Dashboards → Energy → Add gas source → the reading sensor.</li>
        </ul>`)}
      ${s("Privacy and who can do what", `
        <ul>
          <li>Built-in reader: photos stay on Home Assistant. Only the AI Task engine sends them to the AI integration you chose.</li>
          <li>Everyone with a Home Assistant login can add, confirm and reject readings.</li>
          <li>Only administrators can calibrate, change the meter or forget learned digits.</li>
        </ul>`)}`;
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
      b.addEventListener("click", (ev) => {
        ev.preventDefault();
        this._tab = b.dataset.tab;
        this._drawArmed = false;
        this._render();
        if (this._tab === "history" && this.profile) this._loadUsage();
        root.querySelector(".content")?.scrollTo?.(0, 0);
      })
    );
    root.querySelectorAll("[data-page]").forEach((b) =>
      b.addEventListener("click", () => {
        this._page = Number(b.dataset.page);
        this._editing = this._deleting = null;
        this._run(async () => {}).then(() => root.querySelector(".content")?.scrollTo?.(0, 0));
      })
    );
    root.querySelectorAll("[data-mode]").forEach((b) =>
      b.addEventListener("click", () => {
        this._addMode = b.dataset.mode;
        localStorage.setItem(`${DOMAIN}_add_mode`, this._addMode);
        this._render();
      })
    );
    root.querySelectorAll("input.file").forEach((f) => f.addEventListener("change", (ev) => this._upload(ev.target.files?.[0])));
    root.querySelectorAll("input.val").forEach((i) => i.addEventListener("input", () => (this._drafts[i.dataset.record] = i.value)));
    root.querySelector("#storage-base")?.addEventListener("change", (e) => {
      this._drafts["storage-base"] = e.target.value;
      this._render();
    });
    for (const id of ["storage-sub", "storage-other"]) root.querySelector(`#${id}`)?.addEventListener("input", (e) => (this._drafts[id] = e.target.value));
    root.querySelectorAll("input.edit-val").forEach((i) => i.addEventListener("input", () => (this._drafts[`edit-${i.dataset.record}`] = i.value)));
    const num = (id) => {
      const v = root.querySelector(id)?.value;
      return v === "" || v === undefined ? null : parseInt(v, 10);
    };
    const tilt = root.querySelector("#tilt");
    tilt?.addEventListener("input", () => {
      root.querySelector("#tilt-val").textContent = `${parseFloat(tilt.value).toFixed(2)}°`;
    });
    tilt?.addEventListener("change", () => this._level(parseFloat(tilt.value)));
    root.querySelector("#intdig")?.addEventListener("input", () => {
      this._cal.integer_digits = num("#intdig");
      this._drawCanvas();
    });
    root.querySelector("#decdig")?.addEventListener("input", () => {
      this._cal.decimal_digits = num("#decdig") ?? 0;
      this._drawCanvas();
    });
    root.querySelector("#hint")?.addEventListener("change", (ev) => (this._cal.meter_id_hint = ev.target.value));
    root.querySelectorAll("img[data-open]").forEach((img) =>
      img.addEventListener("click", () => {
        if (!img.src) return;
        this._lightbox = img.src;
        this._render();
      })
    );
    root.querySelectorAll("[data-nudge]").forEach((b) => b.addEventListener("click", () => this._nudge(b.dataset.nudge)));

    root.querySelectorAll("[data-act]").forEach((btn) =>
      btn.addEventListener("click", (ev) => {
        const id = btn.dataset.record;
        const val = () => root.querySelector(`input.val[data-record="${id}"]`)?.value?.trim();
        switch (btn.dataset.act) {
          case "menu":
            return this._menu();
          case "close-msg":
            this._message = null;
            return this._render();
          case "close-lightbox":
            this._lightbox = null;
            return this._render();
          case "storage": {
            const base = root.querySelector("#storage-base")?.value;
            const folder = base === "other"
              ? (root.querySelector("#storage-other")?.value || "").trim()
              : [base.replace(/\/$/, ""), (root.querySelector("#storage-sub")?.value || "").trim().replace(/^\/+|\/+$/g, "")].filter(Boolean).join("/");
            if (!folder) return this._say("Choose a folder.", true);
            if (!confirm(`Keep the photos in ${folder}? Existing photos are moved there.`)) return;
            return this._run(async () => {
              const r = await this._ws("set_storage", { entry_id: this.profile.entry_id, folder });
              for (const k of ["storage-base", "storage-sub", "storage-other"]) delete this._drafts[k];
              this._message = { text: `Photos are now kept in ${r.storage_dir}.` + (r.moved ? ` ${r.moved} file(s) moved.` : "") + (r.left ? ` ${r.left} file(s) could not be moved: a file with the same name was already there.` : "") };
            });
          }
          case "ask-delete":
            this._deleting = id;
            this._editing = null;
            return this._render();
          case "cancel-delete":
            this._deleting = null;
            return this._render();
          case "delete": {
            const deletePhoto = root.querySelector("#delete-photo")?.checked ?? true;
            return this._run(async () => {
              const r = await this._ws("delete", { entry_id: this.profile.entry_id, record_id: id, delete_photo: deletePhoto });
              this._deleting = null;
              const energy = r.energy_fix === "scheduled" ? " The Energy dashboard will be corrected within about two hours." : r.energy_fix === "unavailable" ? " The Energy statistics can't be corrected: the recorder isn't running." : "";
              this._message = { text: `Reading deleted${r.photo_deleted ? " with its photo" : ""}.${energy}` };
            });
          }
          case "edit":
            this._editing = id;
            this._render();
            this.shadowRoot.querySelector(`input.edit-val[data-record="${id}"]`)?.focus();
            return;
          case "cancel-edit":
            this._editing = null;
            return this._render();
          case "save-edit": {
            const v = root.querySelector(`input.edit-val[data-record="${id}"]`)?.value?.trim();
            return v ? this._resolve(id, { value: v }, true) : this._say("Type the correct reading.", true);
          }
          case "reject-saved":
            return confirm("Reject this saved reading? The sensor goes back to the reading before it.") && this._resolve(id, { reject: true }, true);
          case "confirm":
            return this._resolve(id, { value: val() || null });
          case "accept-meter":
            return this._resolve(id, { value: val() || null, accept_meter_id: true });
          case "reject":
            return confirm("Reject this reading?") && this._resolve(id, { reject: true });
          case "reread":
            return this._reprocess(id, true);
          case "manual": {
            const v = root.querySelector("#manual").value.trim();
            const t = root.querySelector("#manual-time")?.value;
            return v ? this._manual(v, t) : this._say("Type the reading first.", true);
          }
          case "new-meter": {
            const m = root.querySelector(`input.newmeter[data-record="${id}"]`)?.value?.trim();
            const sameModel = btn.dataset.same === "1";
            return m
              ? this._resolve(id, { value: val() || null, new_meter_id: m, same_model: sameModel })
              : this._say("Type the new meter id.", true);
          }
          case "go-calibrate":
            this._tab = "calibrate";
            this._cal = null;
            this._calImage = null;
            return this._refresh();
          case "keep-cal":
            return this._learning("keep_calibration");
          case "relearn":
            return this._learning("relearn");
          case "forget":
            return confirm("Forget all learned digits?") && this._learning("forget");
          case "meterid": {
            const v = root.querySelector("#meterid").value.trim();
            const same = root.querySelector("#samemodel")?.checked ?? true;
            return v ? this._setMeterId(v, same) : this._say("Type the new meter id.", true);
          }
          case "remind":
            return this._sendReminder();
          case "rotate":
            if (Object.values(this._cal.regions).some(Boolean) && !confirm("Rotating clears the boxes. Rotate?")) return;
            this._cal.rotation = ((this._cal.rotation || 0) + 90) % 360;
            this._cal.regions = { reading: null, meter_id: null };
            this._cal.tilt = null; // straightened again for the new orientation
            this._calImage = null;
            return this._render();
          case "auto-tilt":
            return this._level(null);
          case "toggle-zoom":
            this._zoomed = !this._zoomed;
            return this._drawCanvas() || this._render();
          case "pick-region":
            this._calRegion = btn.dataset.region;
            this._drawArmed = false;
            return this._render();
          case "arm-draw":
            this._drawArmed = !this._drawArmed;
            this._render();
            if (this._drawArmed) root.querySelector(".canvas-wrap")?.scrollIntoView({ behavior: "smooth", block: "center" });
            return;
          case "clear-region":
            this._cal.regions = { ...this._cal.regions, [btn.dataset.region]: null };
            return this._render();
          case "save-cal":
            return this._saveCalibration();
          case "test-cal":
            return this._reprocess(this.profile.last_photo.id, false);
        }
        return undefined;
      })
    );
  }
}

const STYLE = `
  :host { display:block; height:100%; background:var(--primary-background-color); color:var(--primary-text-color); font-family:var(--paper-font-body1_-_font-family, Roboto, sans-serif); -webkit-text-size-adjust:100%; }
  * { box-sizing:border-box; }
  a { color:var(--primary-color); }
  .appbar { position:sticky; top:0; z-index:3; display:flex; align-items:center; gap:8px; min-height:56px; padding:0 16px; background:var(--app-header-background-color, var(--primary-color)); color:var(--app-header-text-color, #fff); }
  .appbar .title { font-size:20px; flex:1; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
  .appbar .sub { color:inherit; opacity:.8; font-size:16px; }
  .appbar select { max-width:45%; color:var(--primary-text-color); background:var(--card-background-color); }
  button.icon { background:none; color:inherit; border:none; font-size:22px; min-width:44px; min-height:44px; padding:0; }
  .tabs { position:sticky; top:56px; z-index:2; display:flex; overflow-x:auto; background:var(--app-header-background-color, var(--primary-color)); scrollbar-width:none; }
  .tab { flex:1 0 auto; background:none; color:var(--app-header-text-color, #fff); opacity:.75; border:none; border-bottom:3px solid transparent; border-radius:0; padding:12px 16px; min-height:48px; font-weight:500; }
  .tab.active { opacity:1; border-bottom-color:var(--app-header-text-color, #fff); }
  .content { padding:16px; max-width:860px; margin:0 auto; overflow-wrap:anywhere; min-width:0; padding-bottom:max(48px, env(safe-area-inset-bottom)); }
  .card { background:var(--card-background-color); border-radius:var(--ha-card-border-radius, 12px); padding:16px; margin-bottom:16px; box-shadow:var(--ha-card-box-shadow, 0 1px 3px rgba(0,0,0,.15)); border:1px solid var(--divider-color, transparent); }
  h2 { font-size:18px; font-weight:500; margin:0 0 12px; display:flex; align-items:center; gap:8px; }
  h3 { font-size:15px; font-weight:500; margin:16px 0 8px; }
  p { margin:8px 0; line-height:1.45; }
  ul, ol { padding-left:20px; line-height:1.5; }
  .sub { color:var(--secondary-text-color); font-size:14px; }
  .center { text-align:center; align-self:center; }
  .row { display:flex; gap:8px; align-items:center; flex-wrap:wrap; margin:8px 0; }
  .between { justify-content:space-between; }
  .actions { display:flex; gap:8px; flex-wrap:wrap; margin:12px 0 4px; }
  input, select { font:inherit; font-size:16px; padding:10px 12px; min-height:44px; border-radius:8px; border:1px solid var(--divider-color); background:var(--secondary-background-color, transparent); color:inherit; }
  .field { display:block; margin:12px 0 4px; font-size:14px; color:var(--secondary-text-color); }
  .field input, .field select { display:block; width:100%; margin-top:6px; color:var(--primary-text-color); }
  .field.small { flex:1; min-width:120px; margin-top:0; }
  .big-input { font-size:22px !important; font-variant-numeric:tabular-nums; letter-spacing:1px; }
  button { font:inherit; font-size:15px; cursor:pointer; padding:10px 16px; min-height:44px; border-radius:8px; border:none; background:var(--primary-color); color:var(--text-primary-color, #fff); }
  button.primary { font-weight:500; }
  button.flat { background:transparent; color:var(--primary-color); border:1px solid var(--divider-color); }
  button.danger { color:var(--error-color, #db4437); }
  .pager { display:flex; flex-wrap:wrap; align-items:center; justify-content:center; gap:4px; margin:8px 0; }
  .pager button { min-width:38px; padding:0 6px; }
  .pager button[aria-label] { font-size:22px; line-height:1; }
  .pager .gap { padding:0 2px; color:var(--secondary-text-color); }
  button.danger-fill { background:var(--error-color, #db4437); border-color:var(--error-color, #db4437); color:#fff; }
  .usage-warn { padding:10px 12px; border-radius:8px; background:#ffa00026; border-left:4px solid var(--warning-color, #ffa000); }
  button.wide { width:100%; margin-top:8px; }
  button[disabled] { opacity:.5; cursor:default; }
  .msg { display:flex; align-items:center; gap:8px; padding:8px 8px 8px 16px; border-radius:8px; margin-bottom:16px; background:var(--success-color, #43a047); color:#fff; line-height:1.4; }
  .msg span { flex:1; }
  .msg.err { background:var(--warning-color, #ffa000); color:#000; }
  .hero .value { font-size:40px; font-weight:400; font-variant-numeric:tabular-nums; margin:4px 0; line-height:1.1; word-break:break-all; }
  .hero .value small { font-size:18px; color:var(--secondary-text-color); }
  .chips { display:flex; gap:6px; flex-wrap:wrap; margin-top:12px; }
  .chip { display:inline-block; max-width:100%; padding:4px 10px; border-radius:16px; font-size:13px; background:var(--secondary-background-color); overflow-wrap:anywhere; }
  .chip.ok { background:#43a04733; }
  .chip.warn { background:#ffa00040; }
  .count { font-size:13px; background:var(--warning-color, #ffa000); color:#000; border-radius:10px; padding:1px 8px; }
  .setup { border-left:4px solid var(--primary-color); }
  .steps { list-style:none; padding:0; margin:0 0 8px; }
  .steps li { display:flex; gap:12px; align-items:flex-start; padding:8px 0; }
  .steps .dot { flex:none; width:24px; height:24px; border-radius:50%; border:2px solid var(--primary-color); display:flex; align-items:center; justify-content:center; font-size:14px; }
  .steps li.done { color:var(--secondary-text-color); }
  .steps li.done .dot { background:var(--primary-color); color:var(--text-primary-color, #fff); }
  .pending { padding:12px 0; border-top:1px solid var(--divider-color); display:flex; gap:16px; }
  .pending:first-of-type { border-top:none; }
  .pending .photo { width:180px; height:135px; object-fit:cover; border-radius:8px; background:var(--secondary-background-color); flex:none; cursor:zoom-in; }
  .pending-body { flex:1; min-width:0; }
  .pending-body .between { flex-wrap:nowrap; }
  .pending-body .between .sub { text-align:right; }
  .reasons { margin:8px 0; padding-left:18px; font-size:14px; color:var(--secondary-text-color); }
  .seg { display:flex; border:1px solid var(--divider-color); border-radius:10px; overflow:hidden; margin:4px 0 12px; }
  .seg button { flex:1; border-radius:0; background:transparent; color:var(--primary-text-color); }
  .seg button.on { background:var(--primary-color); color:var(--text-primary-color, #fff); }
  .seg.regions button { display:flex; align-items:center; justify-content:center; gap:6px; }
  .swatch { width:12px; height:12px; border-radius:3px; background:var(--c); border:1px solid rgba(0,0,0,.4); }
  .upload-row { display:grid; grid-template-columns:2fr 1fr; gap:8px; }
  .upload { display:flex; align-items:center; justify-content:center; text-align:center; min-height:72px; padding:12px; border-radius:12px; cursor:pointer; font-size:18px; font-weight:500; background:var(--primary-color); color:var(--text-primary-color, #fff); }
  .upload.secondary { background:transparent; color:var(--primary-color); border:2px dashed var(--primary-color); font-size:15px; }
  .upload.disabled { opacity:.5; pointer-events:none; }
  .upload input { display:none; }
  details.more summary, details.help summary { cursor:pointer; list-style:none; }
  details.more > summary { color:var(--primary-color); padding:8px 0; min-height:40px; }
  details summary::-webkit-details-marker { display:none; }
  details.card > summary h2 { margin:0; }
  details.card > summary h2::after { content:"▾"; margin-left:auto; color:var(--secondary-text-color); transition:transform .2s; }
  details.card[open] > summary h2::after { transform:rotate(180deg); }
  details.card[open] > summary { margin-bottom:8px; }
  .check { display:flex; align-items:center; gap:8px; margin:8px 0; min-height:44px; }
  .check input { width:22px; height:22px; min-height:0; }
  .hist { display:flex; align-items:center; gap:12px; padding:10px 0; border-top:1px solid var(--divider-color); }
  .hist:first-of-type { border-top:none; }
  .hist-main { flex:1; min-width:0; }
  .hist-side { display:flex; flex-direction:column; align-items:flex-end; gap:6px; }
  .editor { margin:8px 0 12px; padding:12px; border-radius:10px; background:var(--secondary-background-color); }
  .wide-photo { width:100%; max-height:300px; object-fit:contain; border-radius:8px; background:#000; cursor:zoom-in; display:block; }
  .hero .small-btn { margin-top:8px; }
  .hist-value { font-size:18px; font-variant-numeric:tabular-nums; }
  .thumb { width:72px; height:54px; object-fit:cover; border-radius:6px; background:var(--secondary-background-color); flex:none; cursor:zoom-in; }
  .thumb.none { display:flex; align-items:center; justify-content:center; cursor:default; }
  .num { display:inline-flex; align-items:center; justify-content:center; width:26px; height:26px; border-radius:50%; background:var(--primary-color); color:var(--text-primary-color, #fff); font-size:14px; }
  .mono { font-variant-numeric:tabular-nums; min-width:64px; }
  input[type=range] { flex:1; min-width:140px; padding:0; border:none; background:none; accent-color:var(--primary-color); }
  .canvas-wrap { width:100%; margin:8px 0; border-radius:8px; outline:3px solid transparent; }
  .canvas-wrap.armed { outline-color:var(--primary-color); }
  .canvas-wrap.armed canvas { touch-action:none; cursor:crosshair; }
  canvas { max-width:100%; display:block; border-radius:8px; touch-action:pan-x pan-y pinch-zoom; }
  canvas#zoom { width:100%; background:#000; }
  .yellow { color:#b59500; }
  .small-btn { min-height:36px; padding:6px 12px; font-size:14px; }
  .nudge { display:flex; gap:16px; flex-wrap:wrap; align-items:center; margin:8px 0; }
  .pad { display:grid; grid-template-columns:repeat(3, 52px); gap:6px; }
  .pad.two { grid-template-columns:repeat(2, minmax(110px, 1fr)); }
  .pad button { padding:6px; }
  .digits { display:flex; gap:6px; flex-wrap:wrap; margin:8px 0; }
  .digits span { display:flex; flex-direction:column; align-items:center; min-width:38px; padding:4px; border-radius:6px; background:#43a04722; font-size:12px; }
  .digits span b { font-size:18px; }
  .digits span.missing { background:#ffa00033; }
  .card.warn { border-left:4px solid var(--warning-color, #ffa000); }
  .card.inner { box-shadow:none; background:var(--secondary-background-color); margin:12px 0 0; }
  .lightbox { position:fixed; inset:0; z-index:10; background:rgba(0,0,0,.9); display:flex; align-items:center; justify-content:center; }
  .lightbox img { max-width:100%; max-height:100%; object-fit:contain; }
  .lightbox .close { position:absolute; top:max(8px, env(safe-area-inset-top)); right:8px; color:#fff; }
  @media (max-width: 600px) {
    .content { padding:12px 8px 48px; }
    .card { padding:14px; border-radius:10px; }
    .pending { flex-direction:column; gap:10px; }
    .pending .photo { width:100%; height:auto; max-height:260px; aspect-ratio:4/3; }
    .actions button { flex:1 1 auto; }
    .actions button.primary { flex-basis:100%; }
    .upload-row { grid-template-columns:1fr; }
    .hero .value { font-size:34px; }
    .appbar .title { font-size:18px; }
  }
`;

customElements.define("gas-meter-reader-panel", GasMeterReaderPanel);
