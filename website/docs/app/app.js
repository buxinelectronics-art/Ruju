(function () {
  "use strict";

  const $ = (sel, root = document) => root.querySelector(sel);
  const app = $("#app");
  const topBar = $("#top-bar");
  const bottomNav = $("#bottom-nav");
  const screenTitle = $("#screen-title");
  const toastEl = $("#toast");

  // Keep in sync with website/docs/app/sw.js CACHE name (v8…).
  const APP_VERSION = "8-teach";
  // Legacy hash routes only — app is open (no email/password). Redirected away in render().
  const AUTH_VIEWS = new Set([
    "login", "register", "forgot", "reset", "verify", "complete-profile",
  ]);
  const MAIN_TITLES = {
    devices: "Home",
    add: "Add Device",
    worship: "Worship",
    adhan: "Adhan",
    salawat: "Salawat",
    azkar: "Azkar",
    "azkar-read": "Azkar",
    hadith: "Daily Hadith",
    "hadith-read": "Hadith",
    subscribe: "Subscribe",
    payments: "Payments",
    profile: "Account",
    help: "Help",
    "device-settings": "Device settings",
    quran: "Quran",
    device: "Device",
    tasbih: "Tasbih",
    hijri: "Hijri calendar",
    "quran-tools": "Quran tools",
    qibla: "Qibla",
    "prayer-log": "Prayer tracker",
    zakat: "Zakat calculator",
    "daily-ayah": "Daily Ayah",
    "daily-dua": "Daily Dua",
    names99: "99 Names",
    songs: "Songs",
    "worship-features": "Worship settings",
  };
  const NAV_SECTION = {
    devices: "devices", worship: "worship", adhan: "worship", salawat: "worship",
    azkar: "worship", "azkar-read": "worship", hadith: "worship", "hadith-read": "worship",
    tasbih: "worship", hijri: "worship", "prayer-log": "worship", qibla: "worship",
    zakat: "worship", "worship-features": "worship", songs: "worship",
    quran: "quran", "quran-tools": "quran", "daily-ayah": "quran", "daily-dua": "quran", names99: "quran",
    device: "device", add: "device", subscribe: "device", "device-settings": "device",
    profile: "profile", payments: "profile", help: "profile",
  };
  const CONTENT_BASE = (window.RUJU_CONTENT || "https://buxinelectronics-art.github.io/Ruju").replace(/\/$/, "");
  const PRAYER_NAMES = ["fajr", "dhuhr", "asr", "maghrib", "isha"];
  const KAABA_LAT = 21.4225;
  const KAABA_LON = 39.8262;
  const ISLAMIC_EVENTS = [
    { key: "ramadan", name: "Ramadan (approx. start)", month: 9, day: 1,
      note: "Dates vary by moon sighting — confirm locally." },
    { key: "eid-fitr", name: "Eid al-Fitr (approx.)", month: 10, day: 1,
      note: "After Ramadan; confirm with your community." },
    { key: "eid-adha", name: "Eid al-Adha (approx.)", month: 12, day: 10,
      note: "Based on the lunar calendar; confirm locally." },
    { key: "mawlid", name: "Mawlid an-Nabi (approx.)", month: 3, day: 12,
      note: "Observance varies; confirm locally." },
  ];
  const UI_START_OPTIONS = [
    { id: "home", label: "Home menu" },
    { id: "quran", label: "Quran" },
    { id: "ustaz", label: "Ustaz (ayah)" },
    { id: "adhan", label: "Adhan" },
    { id: "huruf", label: "Huruf" },
    { id: "songs", label: "Songs" },
    { id: "azkar", label: "Azkar" },
    { id: "hadith", label: "Hadith (Pro)" },
    { id: "tasbih", label: "Tasbih" },
    { id: "qa", label: "Q&A (Pro)" },
  ];
  const UI_MENU_PERMANENT = ["quran", "ustaz", "settings"];
  const UI_MENU_META = [
    { id: "quran", label: "Quran", icon: "ق", desc: "Listen to the Holy Quran on the player.", permanent: true },
    { id: "ustaz", label: "Ustaz AI", icon: "ع", desc: "Ask about an ayah. Pro unlocks answers on device.", permanent: true, pro: true },
    { id: "adhan", label: "Adhan & prayer times", icon: "أ", desc: "Prayer times and Adhan alerts." },
    { id: "huruf", label: "Huruf", icon: "ح", desc: "Arabic letter practice." },
    { id: "hadith", label: "Hadith", icon: "ح", desc: "Daily Hadith on the player.", pro: true },
    { id: "qa", label: "Q&A", icon: "؟", desc: "Islamic Q&A on the player.", pro: true },
    { id: "songs", label: "Songs / nasheeds", icon: "ن", desc: "Nasheed and song library." },
    { id: "azkar", label: "Adhkar", icon: "ذ", desc: "Morning, evening and night remembrances." },
    { id: "tasbih", label: "Tasbih", icon: "س", desc: "Digital tasbih counter on the device." },
    { id: "ayah", label: "Ayah of the day", icon: "آ", desc: "Show a daily ayah on the player." },
    { id: "dua", label: "Dua", icon: "د", desc: "Daily dua content on the player." },
    { id: "names", label: "99 Names", icon: "٩", desc: "Asma ul-Husna on the player." },
    { id: "faith", label: "Faith", icon: "F", desc: "Belief lessons from the teaching catalog." },
    { id: "pillars", label: "Five Pillars", icon: "5", desc: "Shahada, salah, zakat, sawm, hajj." },
    { id: "prayer_g", label: "Prayer guide", icon: "P", desc: "Wudu, ghusl, tayammum and salah overview." },
    { id: "ramadan_g", label: "Ramadan", icon: "R", desc: "Fasting basics and suhoor/iftar." },
    { id: "hajj", label: "Hajj & Umrah", icon: "H", desc: "Pilgrimage overview." },
    { id: "calendar", label: "Islamic calendar", icon: "C", desc: "Hijri months and special days." },
    { id: "prophets", label: "Prophets", icon: "N", desc: "Messengers and history overview." },
    { id: "manners", label: "Manners", icon: "M", desc: "Character and daily manners." },
    { id: "family", label: "Family", icon: "Y", desc: "Parents, family and kindness." },
    { id: "janazah", label: "Janazah", icon: "J", desc: "Remembering death; seek local guidance for rites." },
    { id: "quran_b", label: "Quran basics", icon: "Q", desc: "What the Quran is and how to begin." },
    { id: "quiz", label: "Quiz", icon: "?", desc: "Simple quiz notes; more in Q&A." },
    { id: "newmuslim", label: "New Muslim", icon: "U", desc: "First steps for new Muslims." },
    { id: "lectures", label: "Lectures", icon: "L", desc: "Audio lectures and nasheeds (links from Admin)." },
    { id: "daily", label: "Daily lesson", icon: "D", desc: "One short lesson per day." },
    { id: "ramadan_cd", label: "Ramadan countdown", icon: "⏱", desc: "Days to or within Ramadan." },
    { id: "qibla", label: "Qibla", icon: "↗", desc: "Qibla bearing in degrees (use a compass)." },
    { id: "settings", label: "Settings", icon: "⚙", desc: "Wi-Fi, time and Salawat — always available.", permanent: true },
  ];
  const UI_MENU_DEFAULT = ["quran", "ustaz", "settings"];

  const state = {
    user: null,
    csrf: "",
    sessionToken: localStorage.getItem("ruju_session") || "",
    devices: [],
    plans: null,
    providers: null,
    payments: [],
    cities: null,
    citiesAttr: "",
    selectedCity: null,
    subscribePid: "",
    selectedPlan: { period: "monthly", provider: "modempay" },
    postClaimPid: "",
  };

  function saveSession(token, csrf) {
    if (token) {
      state.sessionToken = token;
      localStorage.setItem("ruju_session", token);
    }
    if (csrf) state.csrf = csrf;
  }

  function clearSession() {
    state.sessionToken = "";
    state.csrf = "";
    state.user = null;
    localStorage.removeItem("ruju_session");
  }

  let toastTimer = 0;
  const API = (window.RUJU_API || "https://ruju-zxb0.onrender.com").replace(/\/$/, "");
  const WAKE_MAX_MS = 180000; // wait for Render only on auth/settings/AI
  const WAKE_GAP_MS = 2500;
  const CACHE_USER_KEY = "ruju_cache_user_v1";
  const CACHE_DEVICES_KEY = "ruju_cache_devices_v1";
  const CACHE_PRO_KEY = "ruju_cache_pro_v1";
  let wakeRetryHandler = null;

  function toast(msg, kind) {
    clearTimeout(toastTimer);
    toastEl.textContent = msg;
    toastEl.className = "toast" + (kind ? " " + kind : "");
    toastEl.classList.remove("hidden");
    toastTimer = setTimeout(() => toastEl.classList.add("hidden"), 4000);
  }

  function sleep(ms) {
    return new Promise((r) => setTimeout(r, ms));
  }

  function workerBase() {
    const fromPlans = state.plans && state.plans.worker_base;
    return (window.RUJU_WORKER || fromPlans || "https://ruju.buxinelectronics.workers.dev").replace(/\/$/, "");
  }

  function ensureTestBanner(mode) {
    let el = document.getElementById("test-mode-banner");
    if ((mode || "test") === "test") {
      if (!el) {
        el = document.createElement("div");
        el.id = "test-mode-banner";
        el.className = "test-mode-banner";
        el.textContent = "TEST MODE — no real charges";
        document.body.prepend(el);
      }
      el.classList.remove("hidden");
    } else if (el) {
      el.classList.add("hidden");
    }
  }

  function showWakeOverlay(on, text, showRetry) {
    const ov = $("#wake-overlay");
    if (!ov) return;
    ov.classList.toggle("hidden", !on);
    const t = ov.querySelector(".wake-text");
    if (t && text) t.textContent = text;
    const retry = $("#wake-retry");
    if (retry) {
      retry.classList.toggle("hidden", !showRetry);
      retry.onclick = showRetry && wakeRetryHandler ? wakeRetryHandler : null;
    }
  }

  /** Quiet background wake — must not change page display. */
  function quietWakeServer() {
    try {
      fetch(API + "/api/health", { method: "GET", mode: "cors", cache: "no-store" }).catch(() => {});
    } catch (_) {}
  }

  function isWakeStatus(status) {
    return status === 0 || status === 502 || status === 503 || status === 504 || status === 520 || status === 522 || status === 524;
  }

  function setBusy(btn, on, label) {
    if (!btn) return;
    if (on) {
      if (!btn.dataset.label) btn.dataset.label = btn.textContent;
      btn.disabled = true;
      btn.textContent = label || "Loading…";
      btn.classList.add("is-loading");
    } else {
      btn.disabled = false;
      btn.textContent = btn.dataset.label || btn.textContent;
      btn.classList.remove("is-loading");
    }
  }

  function isPublicAuthPath(path) {
    return /\/api\/user\/(guest|login|register|google|forgot-password|reset-password|verify-email)(\?|$)/.test(path);
  }

  async function api(path, opts = {}) {
    const method = (opts.method || "GET").toUpperCase();
    const wake = opts.wake !== false; // retry while Render boots
    const url = path.startsWith("http") ? path : API + path;
    const init = {
      method,
      credentials: "omit",
      headers: { Accept: "application/json", ...(opts.headers || {}) },
    };
    // Do not send session headers on login/register — they force a CORS preflight
    // that fails if an old/stale token is in localStorage.
    if (state.sessionToken && !isPublicAuthPath(path) && opts.auth !== false) {
      init.headers["Authorization"] = "Bearer " + state.sessionToken;
      init.headers["X-Ruju-Session"] = state.sessionToken;
    }
    if (state.csrf && method !== "GET" && method !== "HEAD" && !isPublicAuthPath(path)) {
      init.headers["X-CSRF-Token"] = state.csrf;
    }
    if (opts.body !== undefined) {
      init.headers["Content-Type"] = "application/json";
      const body = typeof opts.body === "object" && opts.body !== null
        ? { ...opts.body, csrf: state.csrf || undefined }
        : opts.body;
      init.body = JSON.stringify(body);
    }

    const deadline = Date.now() + (wake ? WAKE_MAX_MS : 20000);
    let lastMsg = "Request failed";
    let wokeNotice = false;
    const showOverlay = opts.wakeOverlay !== false && wake;
    while (Date.now() < deadline) {
      try {
        const res = await fetch(url, init);
        if (wake && isWakeStatus(res.status)) {
          if (!wokeNotice) {
            wokeNotice = true;
            if (showOverlay) {
              showWakeOverlay(true, "Getting ready, this takes about a minute. Please wait.", false);
            } else {
              toast("Server is waking up, please wait", "warn");
            }
          }
          await sleep(WAKE_GAP_MS);
          continue;
        }
        let data = null;
        const ct = res.headers.get("content-type") || "";
        if (ct.includes("application/json")) {
          try {
            data = await res.json();
          } catch (_) {
            data = null;
          }
        }
        if (!res.ok) {
          const err = (data && (data.error || data.message)) || res.statusText || "Request failed";
          // Auth/validation errors: do not keep retrying
          if (res.status >= 400 && res.status < 500 && res.status !== 408 && res.status !== 429) {
            if (showOverlay) showWakeOverlay(false);
            throw new Error(err);
          }
          if (wake) {
            lastMsg = err;
            await sleep(WAKE_GAP_MS);
            continue;
          }
          throw new Error(err);
        }
        if (showOverlay && wokeNotice) showWakeOverlay(false);
        return data;
      } catch (e) {
        if (e && e.message && !/failed to fetch|network|load failed|abort/i.test(e.message)
            && e.name !== "TypeError") {
          if (showOverlay) showWakeOverlay(false);
          throw e;
        }
        lastMsg = (e && e.message) || "Request failed";
        if (!wake) throw e;
        if (!wokeNotice) {
          wokeNotice = true;
          if (showOverlay) {
            showWakeOverlay(true, "Getting ready, this takes about a minute. Please wait.", false);
          } else {
            toast("Server is waking up, please wait", "warn");
          }
        }
        await sleep(WAKE_GAP_MS);
      }
    }
    if (showOverlay) {
      showWakeOverlay(true, "Still getting ready. You can try again.", true);
      wakeRetryHandler = () => {
        showWakeOverlay(false);
        return api(path, opts);
      };
    }
    throw new Error(lastMsg || "Server is waking up, please wait — tap retry");
  }

  function cacheProLocal(status) {
    try {
      if (!status) return;
      localStorage.setItem(CACHE_PRO_KEY, JSON.stringify({
        any_pro: !!status.any_pro,
        devices: (status.devices || []).map((d) => ({
          id: d.id || d.product_id,
          you_are_pro: !!d.you_are_pro,
          plan: d.plan,
          plan_expires_at: d.plan_expires_at || null,
        })),
        saved_at: Date.now(),
      }));
    } catch (_) {}
  }
  function loadCachedPro() {
    try { return JSON.parse(localStorage.getItem(CACHE_PRO_KEY) || "null"); } catch (_) { return null; }
  }

  function cacheUserLocal(user) {
    try {
      if (!user) return;
      const safe = {
        id: user.id, name: user.name, email: user.email,
        country: user.country, city: user.city, timezone: user.timezone,
      };
      localStorage.setItem(CACHE_USER_KEY, JSON.stringify(safe));
    } catch (_) {}
  }
  function cacheDevicesLocal(devices) {
    try {
      localStorage.setItem(CACHE_DEVICES_KEY, JSON.stringify(devices || []));
    } catch (_) {}
  }
  function loadCachedUser() {
    try { return JSON.parse(localStorage.getItem(CACHE_USER_KEY) || "null"); } catch (_) { return null; }
  }
  function loadCachedDevices() {
    try { return JSON.parse(localStorage.getItem(CACHE_DEVICES_KEY) || "[]"); } catch (_) { return []; }
  }

  function esc(s) {
    const d = document.createElement("div");
    d.textContent = s == null ? "" : String(s);
    return d.innerHTML;
  }

  function fmtDate(ts) {
    if (!ts) return "—";
    const d = new Date(typeof ts === "number" && ts < 1e12 ? ts * 1000 : ts);
    if (Number.isNaN(d.getTime())) return "—";
    return d.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
  }

  function parseRoute() {
    const hash = location.hash.replace(/^#\/?/, "") || "devices";
    const [view, query] = hash.split("?");
    const params = new URLSearchParams(query || "");
    const qs = new URLSearchParams(location.search);
    ["token", "pid", "code", "claim", "claim_code", "c", "g", "s", "sticker"].forEach((k) => {
      if (qs.get(k) && !params.get(k)) params.set(k, qs.get(k));
    });
    // Permanent sticker: ?s=LONGCODE (len>=12). Keep ?s=1 as subscribe shortcut.
    const rawS = (params.get("s") || params.get("sticker") || "").replace(/[^A-Za-z0-9]/g, "").toUpperCase();
    if (rawS.length >= 12) {
      sessionStorage.setItem("ruju_sticker_code", rawS.slice(0, 24));
      sessionStorage.removeItem("ruju_claim_code");
    } else if (sessionStorage.getItem("ruju_sticker_code") && !params.get("c")) {
      /* keep existing sticker in session */
    }
    const code = params.get("c") || params.get("code") || params.get("claim") || params.get("claim_code")
      || sessionStorage.getItem("ruju_claim_code") || "";
    if (code && rawS.length < 12) {
      sessionStorage.setItem("ruju_claim_code", code.replace(/[^A-Za-z0-9]/g, "").toUpperCase().slice(0, 6));
    }
    if (params.get("pid")) {
      sessionStorage.setItem("ruju_claim_product_id", params.get("pid"));
    }
    if (params.get("g") === "pro" || params.get("s") === "1") {
      if (!hash || hash === "devices") return { view: "subscribe", params };
    }
    return { view: view || "devices", params };
  }

  function setRoute(view, params) {
    const q = params && [...params.entries()].length
      ? "?" + new URLSearchParams(params).toString()
      : "";
    const next = "#/" + view + q;
    if (location.hash !== next) location.hash = next;
    else render();
  }

  function setNavVisible(on) {
    topBar.classList.toggle("hidden", !on);
    bottomNav.classList.toggle("hidden", !on);
  }

  function syncNav(view) {
    const section = NAV_SECTION[view] || "devices";
    bottomNav.querySelectorAll("button").forEach((btn) => {
      const on = btn.dataset.nav === section;
      btn.toggleAttribute("aria-current", on ? "page" : false);
    });
  }

  function primaryPid() {
    return (state.devices[0] && state.devices[0].id) || "";
  }

  function hijriString(adj) {
    const d = new Date();
    if (adj) d.setDate(d.getDate() + adj);
    try {
      return new Intl.DateTimeFormat(undefined, {
        day: "numeric", month: "long", year: "numeric", calendar: "islamic-umalqura",
      }).format(d);
    } catch (_) {
      try {
        return new Intl.DateTimeFormat(undefined, {
          day: "numeric", month: "long", year: "numeric", calendar: "islamic",
        }).format(d);
      } catch (__) {
        return d.toLocaleDateString();
      }
    }
  }

  function qiblaBearing(lat, lon) {
    const phi1 = (lat * Math.PI) / 180;
    const phi2 = (KAABA_LAT * Math.PI) / 180;
    const dLon = ((KAABA_LON - lon) * Math.PI) / 180;
    const y = Math.sin(dLon);
    const x = Math.cos(phi1) * Math.tan(phi2) - Math.sin(phi1) * Math.cos(dLon);
    let brng = (Math.atan2(y, x) * 180) / Math.PI;
    return (brng + 360) % 360;
  }

  function nextPrayerFromCompanion(companion) {
    const days = (companion && companion.days) || [];
    if (!days.length) return null;
    const now = Date.now();
    const labels = { fajr: "Fajr", dhuhr: "Dhuhr", asr: "Asr", maghrib: "Maghrib", isha: "Isha" };
    for (const day of days) {
      if (!day || typeof day !== "object") continue;
      for (const name of PRAYER_NAMES) {
        const raw = day[name] || day[name + "_time"];
        if (!raw) continue;
        const ts = typeof raw === "number"
          ? (raw < 1e12 ? raw * 1000 : raw)
          : new Date(raw).getTime();
        if (!Number.isNaN(ts) && ts > now) {
          const t = new Date(ts);
          return {
            name: labels[name] || name,
            time: t.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" }),
          };
        }
      }
    }
    return null;
  }

  async function saveCompanionPatch(pid, patch, btn, okMsg) {
    const data = await api("/api/user/devices/" + encodeURIComponent(pid) + "/companion", {
      method: "PATCH",
      body: { companion: patch },
    });
    const ver = (data.companion && data.companion.companion_version) || "";
    const msg = okMsg || (
      ver ? "Saved. Sent to device on next check-in (companion v" + ver + ")." : "Saved. Sent to device on next check-in."
    );
    if (btn) setBusy(btn, false);
    toast(msg, "ok");
    return data.companion || {};
  }

  async function silentForHour(pid) {
    if (!pid) {
      toast("Select a device first.", "error");
      return;
    }
    try {
      const data = await api("/api/user/devices/" + encodeURIComponent(pid) + "/companion/silent", {
        method: "POST",
      });
      const until = (data.silent_until || 0) * 1000;
      const when = until ? new Date(until).toLocaleTimeString() : "";
      toast(when ? "Silent until " + when + ". Sent to device." : "Silent for 1 hour. Sent to device.", "ok");
    } catch (err) {
      toast(err.message, "error");
    }
  }

  function formData(form) {
    const fd = new FormData(form);
    const o = {};
    fd.forEach((v, k) => {
      o[k] = v;
    });
    return o;
  }

  async function openGuestSession() {
    clearSession();
    const data = await api("/api/user/guest", {
      method: "POST",
      body: {},
      wake: true,
      auth: false,
    });
    if (!data || !data.session_token || !data.user) {
      throw new Error("Could not open the app. Try again in a moment.");
    }
    saveSession(data.session_token, data.csrf);
    state.user = data.user;
    cacheUserLocal(data.user);
    if (data.plans) state.plans = data.plans;
    if (data.providers) state.providers = data.providers;
    return true;
  }

  async function ensureOpenAccess() {
    const ok = await loadUser();
    if (ok && state.user) return true;
    try {
      return await openGuestSession();
    } catch (err) {
      toast(err.message || "Could not open the app", "error");
      return false;
    }
  }

  async function loadUser() {
    // Show cached profile immediately; refresh from server without blocking UI on wake.
    const cached = loadCachedUser();
    if (cached && state.sessionToken) {
      state.user = cached;
    }
    if (!state.sessionToken) {
      return false;
    }
    try {
      const data = await api("/api/user/me", { wake: false, wakeOverlay: false });
      if (!data || !data.user) {
        if (!cached) clearSession();
        return Boolean(cached && state.sessionToken);
      }
      state.user = data.user;
      cacheUserLocal(data.user);
      saveSession(data.session_token || state.sessionToken, data.csrf || "");
      if (data.plans) state.plans = data.plans;
      if (data.providers) state.providers = data.providers;
      return true;
    } catch (_) {
      if (cached && state.sessionToken) {
        state.user = cached;
        return true;
      }
      clearSession();
      return false;
    }
  }

  // [FIX-9.0] owner app only — push browser offset→POSIX (never IANA to device)
  async function syncPhoneTimeToDevices(opts) {
    if (!state.sessionToken) return null;
    const o = opts || {};
    try {
      const iana = (o.iana || Intl.DateTimeFormat().resolvedOptions().timeZone || "").trim();
      const utcOffsetMin = o.utc_offset_min != null
        ? Number(o.utc_offset_min)
        : -new Date().getTimezoneOffset();
      const epoch = Math.floor(Date.now() / 1000);
      const body = {
        timezone: iana,
        utc_offset_min: utcOffsetMin,
        epoch,
        mode: o.mode || "auto",
      };
      if (o.pid) body.product_id = o.pid;
      if (!o.skipGeo && navigator.geolocation) {
        await new Promise((resolve) => {
          navigator.geolocation.getCurrentPosition(
            (pos) => {
              body.latitude = pos.coords.latitude;
              body.longitude = pos.coords.longitude;
              resolve();
            },
            () => resolve(),
            { timeout: 5000, maximumAge: 600000 },
          );
        });
      }
      const res = await api("/api/user/time-sync", { method: "POST", body });
      return res;
    } catch (_) {
      return null;
    }
  }

  async function loadDevices() {
    try {
      const data = await api("/api/user/devices");
      state.devices = data.devices || [];
      if (!Array.isArray(state.devices)) state.devices = [];
      cacheDevicesLocal(state.devices);
    } catch (e) {
      const cached = loadCachedDevices();
      if (cached && cached.length) {
        state.devices = cached;
        toast("Showing saved devices — server is waking up", "warn");
        return;
      }
      throw e;
    }
  }

  async function loadCities() {
    if (state.cities) return state.cities;
    try {
      const res = await fetch("./data/cities.json", { credentials: "omit" });
      const data = await res.json();
      state.cities = data.cities || [];
      state.citiesAttr = data.attribution || "";
      return state.cities;
    } catch (_) {
      state.cities = [];
      return state.cities;
    }
  }

  function cityFieldsHtml(prefix) {
    return `
      <div class="field"><label>Country</label>
        <input name="country" id="${prefix}-country" autocomplete="country-name" required>
      </div>
      <div class="field"><label>City</label>
        <input name="city" id="${prefix}-city" list="${prefix}-city-list" autocomplete="address-level2" required>
        <datalist id="${prefix}-city-list"></datalist>
        <input type="hidden" name="lat" id="${prefix}-lat">
        <input type="hidden" name="lon" id="${prefix}-lon">
        <input type="hidden" name="timezone" id="${prefix}-tz">
        <input type="hidden" name="prayer_method" id="${prefix}-method">
      </div>
      <div class="field"><label>Address</label><textarea name="address" rows="2" required></textarea></div>`;
  }

  async function wireCitySearch(prefix) {
    await loadCities();
    const cityIn = $("#" + prefix + "-city");
    const countryIn = $("#" + prefix + "-country");
    const list = $("#" + prefix + "-city-list");
    if (!cityIn || !list) return;
    const fillList = (q) => {
      const qq = (q || "").toLowerCase();
      const matches = (state.cities || [])
        .filter((c) => !qq || c.name.toLowerCase().includes(qq) || c.country.toLowerCase().includes(qq))
        .slice(0, 40);
      list.innerHTML = matches.map((c) =>
        `<option value="${esc(c.name)}" label="${esc(c.country)}"></option>`
      ).join("");
    };
    fillList("");
    const apply = () => {
      const name = (cityIn.value || "").trim();
      const hit = (state.cities || []).find((c) => c.name.toLowerCase() === name.toLowerCase()
        || (`${c.name}, ${c.country}`).toLowerCase() === name.toLowerCase());
      if (!hit) return;
      cityIn.value = hit.name;
      if (countryIn && !countryIn.value) countryIn.value = hit.country;
      else if (countryIn) countryIn.value = hit.country;
      const lat = $("#" + prefix + "-lat");
      const lon = $("#" + prefix + "-lon");
      const tz = $("#" + prefix + "-tz");
      const meth = $("#" + prefix + "-method");
      if (lat) lat.value = hit.lat;
      if (lon) lon.value = hit.lon;
      if (tz) tz.value = hit.tz || "";
      if (meth) meth.value = hit.method || "MWL";
      state.selectedCity = hit;
    };
    cityIn.addEventListener("input", () => fillList(cityIn.value));
    cityIn.addEventListener("change", apply);
    cityIn.addEventListener("blur", apply);
  }

  function requireLinkedDevice(view) {
    const open = new Set([
      "add", "help", "profile", "complete-profile", "device", "quran",
      "tasbih", "hijri", "qibla", "zakat", "prayer-log",
      "daily-ayah", "daily-dua", "names99", "quran-tools",
      "subscribe", "payments",
    ]);
    if (open.has(view)) return false;
    if (hasPendingClaim()) {
      setRoute("add");
      return true;
    }
    if (!state.devices.length) {
      setRoute("add");
      return true;
    }
    return false;
  }

  async function loadPlans() {
    // Catalog + prices always from GitHub Pages JSON (works with Render off).
    try {
      const r = await fetch("./plans.json", { cache: "no-cache" });
      if (r.ok) {
        const plans = await r.json();
        state.plans = plans;
        if (plans.worker_base) window.RUJU_WORKER = plans.worker_base;
        ensureTestBanner(plans.mode || "test");
        const modemPk = (plans.modem_public_key || "").trim();
        const paypalCid = (plans.paypal_client_id || "").trim();
        const planIds = !!(plans.paypal_plan_monthly_id && plans.paypal_plan_yearly_id);
        state.providers = {
          modempay: {
            configured: !!(plans.modem_enabled !== false && modemPk),
            enabled: plans.modem_enabled !== false,
          },
          paypal: {
            configured: !!(plans.paypal_enabled !== false && paypalCid && planIds),
            enabled: plans.paypal_enabled !== false,
          },
        };
        return;
      }
    } catch (_) {}
    // Fallback only if Pages JSON missing (should be rare).
    try {
      const data = await api("/api/user/plans", { wake: false, wakeOverlay: false });
      state.plans = data.plans || data;
      state.providers = data.providers || state.providers;
    } catch (_) {
      state.plans = state.plans || {
        title: "Go Pro",
        subtitle: "Unlock AI on your player",
        benefits: [
          "Ustaz AI answers on your device",
          "Hadith on your device",
          "Q&A on your device",
        ],
        modem_monthly_gmd: 150,
        modem_yearly_gmd: 1500,
        paypal_monthly_usd: 4.99,
        paypal_yearly_usd: 49.99,
      };
      state.providers = state.providers || { modempay: { configured: false }, paypal: { configured: false } };
    }
  }

  function loadScriptOnce(src) {
    return new Promise((resolve, reject) => {
      if (document.querySelector(`script[src="${src}"]`)) return resolve();
      const s = document.createElement("script");
      s.src = src;
      s.onload = () => resolve();
      s.onerror = () => reject(new Error("Could not load payment script"));
      document.head.appendChild(s);
    });
  }

  async function fetchProFromWorker(productId) {
    const base = workerBase();
    if (!base || !productId) return null;
    const r = await fetch(base + "/pro/" + encodeURIComponent(productId), {
      headers: { Accept: "application/json" },
    });
    if (!r.ok) return null;
    return r.json();
  }

  async function refreshSubscriptionStatus() {
    const cached = loadCachedPro();
    if (cached) {
      state.subStatus = {
        any_pro: cached.any_pro,
        devices: cached.devices || [],
        reminders: [],
        from_cache: true,
      };
    }
    // Prefer always-on Worker for each known device.
    const devices = state.devices.length ? state.devices : (cached && cached.devices) || [];
    if (workerBase() && devices.length) {
      try {
        const results = await Promise.all(
          devices.map((d) => fetchProFromWorker(d.id || d.product_id).catch(() => null)),
        );
        const mapped = [];
        let any = false;
        results.forEach((row, i) => {
          if (!row) return;
          const id = devices[i].id || devices[i].product_id;
          if (row.you_are_pro) any = true;
          mapped.push({
            id,
            you_are_pro: !!row.you_are_pro,
            plan: row.plan,
            plan_expires_at: row.plan_expires_at,
            cancel_at_period_end: row.cancel_at_period_end,
          });
        });
        if (mapped.length) {
          state.subStatus = { any_pro: any, devices: mapped, reminders: [], source: "worker" };
          cacheProLocal(state.subStatus);
          return state.subStatus;
        }
      } catch (_) {}
    }
    try {
      const st = await api("/api/user/subscription-status", { wake: false, wakeOverlay: false });
      state.subStatus = st;
      cacheProLocal(st);
      return st;
    } catch (_) {
      return state.subStatus || cached || { any_pro: false, devices: [], reminders: [] };
    }
  }

  async function loadPayments() {
    const data = await api("/api/user/payments");
    state.payments = data.payments || data || [];
    if (!Array.isArray(state.payments)) state.payments = [];
  }

  function claimFromStorage() {
    return {
      code: sessionStorage.getItem("ruju_claim_code") || "",
      sticker: sessionStorage.getItem("ruju_sticker_code") || "",
      product_id: sessionStorage.getItem("ruju_claim_product_id") || "",
    };
  }

  function hasPendingClaim() {
    const c = claimFromStorage();
    return Boolean(c.code || c.sticker);
  }

  function clearClaimStorage() {
    sessionStorage.removeItem("ruju_claim_code");
    sessionStorage.removeItem("ruju_sticker_code");
    sessionStorage.removeItem("ruju_claim_product_id");
  }

  /* ---------- views ---------- */

  function redirectAwayFromAuth() {
    maybeGoClaim();
    setRoute(hasPendingClaim() ? "add" : "devices");
  }

  function deviceCard(d) {
    const plan = d.plan || "free";
    const expiry = d.plan_expires_at;
    const cancelAtEnd = d.cancel_at_period_end;
    const renewBtn = plan === "pro"
      ? (cancelAtEnd
        ? `<span class="badge">Ends ${esc(fmtDate(expiry))}</span>`
        : `<button type="button" class="btn btn-sm btn-secondary" data-act="cancel">Cancel renew</button>`)
      : "";
    return `
      <article class="card" data-pid="${esc(d.id)}">
        <h2>${esc(d.name || "Device")}</h2>
        <p class="meta">
          ID: <strong>${esc(d.id)}</strong><br>
          <span class="badge ${d.online ? "badge-on" : "badge-off"}">${d.online ? "Online" : "Offline"}</span>
          <span class="badge badge-plan">${esc(plan)}</span>
          · ${plan === "pro" ? "Until " + esc(fmtDate(expiry)) : "Free"}
          ${cancelAtEnd ? " · Cancelling" : ""}
        </p>
        <div class="btn-row">
          <button type="button" class="btn btn-sm btn-secondary" data-act="rename">Rename</button>
          <button type="button" class="btn btn-sm btn-secondary" data-act="device-settings">Device settings</button>
          <button type="button" class="btn btn-sm btn-secondary" data-act="adhan">Adhan</button>
          <button type="button" class="btn btn-sm btn-primary" data-act="subscribe">${plan === "pro" ? "Renew" : "Subscribe"}</button>
          ${renewBtn}
          <button type="button" class="btn btn-sm btn-danger" data-act="remove">Remove</button>
        </div>
      </article>`;
  }

  async function renderDevices() {
    screenTitle.textContent = MAIN_TITLES.devices;
    app.innerHTML = `<div class="screen empty">Loading…</div>`;
    try {
      await loadDevices();
    } catch (err) {
      app.innerHTML = `<div class="screen empty">${esc(err.message)}</div>`;
      return;
    }
    if (!state.devices.length) {
      app.innerHTML = `
        <div class="screen">
          <h2 style="margin:0 0 8px">As-salamu alaykum</h2>
          <p class="hijri-line" style="margin-bottom:16px">${esc(hijriString(0))}</p>
          <p class="lead">Scan the QR on the player or enter the 6-character claim code.</p>
          <button type="button" class="btn btn-primary btn-lg" id="go-add">Connect device</button>
          <button type="button" class="btn btn-secondary" id="go-worship">Explore worship tools</button>
        </div>`;
      $("#go-add").addEventListener("click", () => setRoute("add"));
      const w = $("#go-worship");
      if (w) w.onclick = () => setRoute("worship");
      return;
    }
    const pid = primaryPid();
    let companion = {};
    try {
      const data = await api("/api/user/devices/" + encodeURIComponent(pid) + "/companion");
      companion = data.companion || {};
    } catch (_) { /* placeholder */ }
    const hijAdj = (companion.ui && companion.ui.hijri_adj) || 0;
    const next = nextPrayerFromCompanion(companion) || { name: "—", time: "Set location in Account" };
    const onlineN = state.devices.filter((d) => d.online).length;
    const proN = state.devices.filter((d) => (d.plan || "") === "pro").length;
    const todayKey = new Date().toISOString().slice(0, 10);
    let azkarDone = localStorage.getItem("ruju_azkar_" + todayKey) === "1";
    let hadithDone = localStorage.getItem("ruju_hadith_" + todayKey) === "1";
    app.innerHTML = `
      <div class="screen">
        <div class="home-hero">
          <div class="label" style="font-size:0.75rem;color:var(--muted);text-transform:uppercase;letter-spacing:0.06em">Next prayer</div>
          <div class="next-prayer">${esc(next.name)} <span style="font-weight:500;font-size:1.1rem;color:var(--accent)">${esc(next.time)}</span></div>
          <div class="hijri-line">${esc(hijriString(hijAdj))}</div>
        </div>
        <div class="home-stat-row">
          <div class="stat-card"><div class="label">Devices online</div><div class="value">${onlineN} / ${state.devices.length}</div></div>
          <div class="stat-card"><div class="label">Pro</div><div class="value">${proN} active</div></div>
          <div class="stat-card"><div class="label">Azkar today</div><div class="value">${azkarDone ? "Done" : "Pending"}</div></div>
          <div class="stat-card"><div class="label">Hadith today</div><div class="value">${hadithDone ? "Done" : "Pending"}</div></div>
        </div>
        <button type="button" class="btn btn-secondary btn-lg" id="home-silent">Silent for 1 hour</button>
        <div style="margin-top:14px">${state.devices.map(deviceCard).join("")}</div>
      </div>`;
    app.querySelectorAll(".card").forEach((card) => {
      const dpid = card.dataset.pid;
      card.querySelectorAll("[data-act]").forEach((btn) => {
        btn.addEventListener("click", () => deviceAction(dpid, btn.dataset.act, card));
      });
    });
    const silentBtn = $("#home-silent");
    if (silentBtn) silentBtn.onclick = () => silentForHour(pid);
    app.querySelectorAll(".home-stat-row .stat-card").forEach((el, i) => {
      if (i === 2) el.style.cursor = "pointer";
      if (i === 3) el.style.cursor = "pointer";
    });
    const statCards = app.querySelectorAll(".home-stat-row .stat-card");
    if (statCards[2]) statCards[2].onclick = () => setRoute("azkar-read");
    if (statCards[3]) statCards[3].onclick = () => setRoute("hadith-read", new URLSearchParams({ pid }));
  }

  async function deviceAction(pid, act) {
    if (act === "rename") {
      const name = prompt("Device name");
      if (!name || !name.trim()) return;
      try {
        await api("/api/user/devices/" + encodeURIComponent(pid), {
          method: "PATCH",
          body: { name: name.trim().slice(0, 60) },
        });
        toast("Renamed.", "ok");
        renderDevices();
      } catch (err) {
        toast(err.message, "error");
      }
      return;
    }
    if (act === "device-settings") {
      setRoute("device-settings", new URLSearchParams({ pid }));
      return;
    }
    if (act === "adhan") {
      setRoute("adhan", new URLSearchParams({ pid }));
      return;
    }
    if (act === "subscribe") {
      setRoute("subscribe", new URLSearchParams({ pid }));
      return;
    }
    if (act === "cancel") {
      if (!confirm("Cancel auto-renewal for this device?")) return;
      try {
        await api("/api/user/devices/" + encodeURIComponent(pid) + "/cancel", { method: "POST" });
        toast("Renewal cancelled.", "ok");
        renderDevices();
      } catch (err) {
        toast(err.message, "error");
      }
      return;
    }
    if (act === "remove") {
      if (!confirm(
        "Remove this device? Cancel auto-renewal first if it is still renewing. "
        + "Remaining paid time stays on the device until it expires; after unlink you cannot manage renewals."
      )) return;
      try {
        await api("/api/user/devices/" + encodeURIComponent(pid), { method: "DELETE" });
        toast("Device removed.", "ok");
        renderDevices();
      } catch (err) {
        toast(err.message, "error");
      }
    }
  }

  function renderPostClaim(pid) {
    screenTitle.textContent = "Device linked";
    state.postClaimPid = pid || "";
    app.innerHTML = `
      <div class="screen">
        <p class="lead">Your device is connected.</p>
        <button type="button" class="btn btn-primary" id="go-pro">Go Pro</button>
        <button type="button" class="btn btn-secondary" id="not-now" style="margin-top:10px">Not now</button>
      </div>`;
    $("#go-pro").addEventListener("click", () => {
      const q = new URLSearchParams();
      if (state.postClaimPid) q.set("pid", state.postClaimPid);
      setRoute("subscribe", q);
    });
    $("#not-now").addEventListener("click", () => setRoute("devices"));
  }

  function renderAdd() {
    screenTitle.textContent = MAIN_TITLES.add;
    const claim = claimFromStorage();
    const prefill = claim.sticker || claim.code || "";
    const isSticker = (claim.sticker || "").length >= 12;
    app.innerHTML = `
      <div class="screen">
        <p class="lead">${isSticker
          ? "Sticker QR detected — tap Claim to link this device."
          : "Scan the sticker QR, or enter the 6-character code shown on the device."}</p>
        <form id="claim-form">
          <div class="field"><label>Claim / sticker code</label>
            <input name="claim_code" required autocomplete="off" maxlength="24"
            value="${esc(prefill)}" placeholder="From sticker QR or device screen"></div>
          <div class="field"><label>Product ID (optional)</label><input name="product_id" autocomplete="off"
            value="${esc(claim.product_id)}" placeholder="QP-XXXXXXXX"></div>
          <button type="submit" class="btn btn-primary">Claim device</button>
        </form>
        <p class="scan-hint">Scanned a QR? The code is pre-filled when available.</p>
      </div>`;
    $("#claim-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const { claim_code, product_id } = formData(e.target);
      const raw = (claim_code || "").trim().replace(/[^A-Za-z0-9]/g, "").toUpperCase();
      const body = raw.length >= 12
        ? { sticker_code: raw }
        : { claim_code: raw };
      if (product_id && product_id.trim()) body.product_id = product_id.trim();
      try {
        const data = await api("/api/user/devices/claim", { method: "POST", body });
        clearClaimStorage();
        toast(data.already_linked ? "Already linked to your account." : "Device linked.", "ok");
        const id = (data && data.device && data.device.id) || "";
        renderPostClaim(id);
      } catch (err) {
        toast(err.message, "error");
      }
    });
  }

  function priceLabel(plans, providers, period, provider) {
    const p = plans || {};
    if (provider === "modempay") {
      const amt = period === "yearly" ? p.modem_yearly_gmd : p.modem_monthly_gmd;
      return amt != null ? `GMD ${amt}` : "GMD —";
    }
    const amt = period === "yearly" ? p.paypal_yearly_usd : p.paypal_monthly_usd;
    return amt != null ? `USD ${amt}` : "USD —";
  }

  async function goHomeOrSubscribe() {
    try {
      const st = await refreshSubscriptionStatus();
      if ((st && st.any_pro) || sessionStorage.getItem("ruju_maybe_later") === "1") {
        syncNav("devices");
        setRoute("devices");
        return;
      }
    } catch (_) {}
    syncNav("profile");
    setRoute("subscribe");
  }

  function newPayRef() {
    const bytes = new Uint8Array(6);
    crypto.getRandomValues(bytes);
    return [...bytes].map((b) => b.toString(16).padStart(2, "0")).join("");
  }

  function startModemSubscribe(pid, period) {
    const plans = state.plans || {};
    const pk = plans.modem_public_key || "";
    const base = plans.modem_checkout_base || "https://test.checkout.modempay.com/api/pay";
    if (!pk) throw new Error("Modem Pay is not available yet. Please try again later.");
    const amount = Number(period === "yearly" ? plans.modem_yearly_gmd : plans.modem_monthly_gmd);
    if (!(amount > 0)) throw new Error("Price not ready");
    const ref = newPayRef();
    const userId = state.user && state.user.id != null ? String(state.user.id) : "";
    const meta = {
      app: "ruju",
      product_id: pid,
      period,
      user_id: userId,
      order_id: "pages_" + ref,
    };
    const returnUrl = new URL("./pay-success.html", location.href);
    returnUrl.searchParams.set("pid", pid);
    returnUrl.searchParams.set("pending", "1");
    const cancelUrl = new URL("./", location.href);
    cancelUrl.hash = "/subscribe?pid=" + encodeURIComponent(pid);
    const form = document.createElement("form");
    form.method = "POST";
    form.action = base;
    const fields = {
      public_key: pk,
      amount: String(Math.round(amount)),
      currency: "GMD",
      return_url: returnUrl.toString(),
      cancel_url: cancelUrl.toString(),
      customer_name: (state.user && state.user.name) || "Ruju user",
      customer_email: (state.user && state.user.email) || "user@ruju.app",
      metadata: JSON.stringify(meta),
    };
    Object.entries(fields).forEach(([k, v]) => {
      const input = document.createElement("input");
      input.type = "hidden";
      input.name = k;
      input.value = v;
      form.appendChild(input);
    });
    document.body.appendChild(form);
    form.submit();
  }

  async function mountPaypalSubscribe(containerId, pid, period) {
    const plans = state.plans || {};
    const clientId = plans.paypal_client_id || "";
    const planId = period === "yearly"
      ? plans.paypal_plan_yearly_id
      : plans.paypal_plan_monthly_id;
    if (!clientId || !planId) {
      throw new Error("PayPal is not available yet. Please try again later.");
    }
    await loadScriptOnce(
      `https://www.paypal.com/sdk/js?client-id=${encodeURIComponent(clientId)}&vault=true&intent=subscription`,
    );
    const el = document.getElementById(containerId);
    if (el) el.replaceChildren();
    const userId = state.user && state.user.id != null ? String(state.user.id) : "0";
    const ref = newPayRef();
    const customId = `ruju:${pid}:${period}:${userId}:${ref}`.slice(0, 127);
    window.paypal.Buttons({
      style: { layout: "vertical", shape: "rect", label: "subscribe" },
      createSubscription(_data, actions) {
        return actions.subscription.create({
          plan_id: planId,
          custom_id: customId,
        });
      },
      onApprove() {
        location.href = "./pay-success.html?pid=" + encodeURIComponent(pid) + "&pending=1";
      },
      onError() {
        toast("PayPal could not start. Please try again.", "error");
      },
    }).render("#" + containerId);
  }

  async function renderSubscribe(params) {
    screenTitle.textContent = "Go Pro";
    const pidHint = params.get("pid") || state.subscribePid || "";
    const paid = params.get("paid") === "1" || params.get("pending") === "1";
    app.innerHTML = `<div class="screen empty">Loading…</div>`;
    await loadPlans();
    try {
      if (state.sessionToken && !state.devices.length) {
        await loadDevices().catch(() => {});
      }
    } catch (_) {}
    await refreshSubscriptionStatus();
    const plans = state.plans || {};
    const prov = state.providers || {};
    const modemOk = prov.modempay && prov.modempay.configured;
    const paypalOk = prov.paypal && prov.paypal.configured;
    const showModemPrices = plans.modem_enabled !== false;
    const period = state.selectedPlan.period || "monthly";
    const mModem = priceLabel(plans, prov, "monthly", "modempay");
    const yModem = priceLabel(plans, prov, "yearly", "modempay");
    const mPay = priceLabel(plans, prov, "monthly", "paypal");
    const yPay = priceLabel(plans, prov, "yearly", "paypal");
    // Prices always from Pages JSON (not from whether keys are configured yet).
    const priceShow = showModemPrices
      ? (period === "yearly" ? yModem : mModem)
      : (period === "yearly" ? yPay : mPay);
    const proDev = (state.subStatus && state.subStatus.devices || []).find((d) => d.you_are_pro);
    const reminders = (state.subStatus && state.subStatus.reminders) || [];
    const pid = pidHint || (state.devices[0] && state.devices[0].id) || "";
    const benefits = Array.isArray(plans.benefits) && plans.benefits.length
      ? plans.benefits
      : [
        "Ustaz AI answers on your device",
        "Hadith on your device",
        "Q&A on your device",
      ];

    if (proDev && !reminders.length && !paid) {
      app.innerHTML = `
        <div class="screen">
          <div class="pro-banner">You are Pro · until ${esc(fmtDate(proDev.plan_expires_at))}</div>
          <div class="hero-sub">
            <div class="badge">Active</div>
            <p class="arabic">بِسْمِ اللَّهِ</p>
            <h2>Your AI is ready</h2>
            <p class="lead">Manage renewal any time. Free features always work.</p>
            <button type="button" class="btn btn-primary" id="sub-home">Continue</button>
            ${proDev.cancel_at_period_end ? "" : `<button type="button" class="btn btn-secondary" id="sub-cancel">Stop auto-renewal</button>`}
          </div>
        </div>`;
      $("#sub-home").onclick = () => setRoute("devices");
      const cbtn = $("#sub-cancel");
      if (cbtn) cbtn.onclick = async () => {
        try {
          await api("/api/user/devices/" + encodeURIComponent(proDev.id) + "/cancel", { method: "POST", body: {} });
          toast("Access continues until the paid period ends.", "ok");
          renderSubscribe(params);
        } catch (err) { toast(err.message, "error"); }
      };
      return;
    }

    app.innerHTML = `
      <div class="screen">
        ${paid ? `<div class="pro-banner" id="pay-pending">Payment received, activating…</div>
          <button type="button" class="btn btn-secondary" id="check-pro" style="margin-bottom:12px">Check again</button>` : ""}
        ${reminders.map((r) => `<div class="remind-banner">${esc(r.message)}
          <button type="button" class="btn btn-gold btn-sm" data-renew="${esc(r.product_id)}" style="margin-top:8px;width:100%">Renew now</button>
        </div>`).join("")}
        <div class="hero-sub">
          <div class="badge">Subscription</div>
          <p class="arabic">ٱلسَّلَامُ عَلَيْكُمْ</p>
          <h2>${esc(plans.title || "Unlock AI on your player")}</h2>
          <p class="lead">${esc(plans.subtitle || "One calm subscription for Ustaz AI, Hadith and Q&A on the device.")}</p>
        </div>
        <ul class="benefit-list">${benefits.map((b) => `<li>${esc(b)}</li>`).join("")}</ul>
        <div class="plan-grid">
          <div class="plan-card ${period === "monthly" ? "selected" : ""}" data-period="monthly">
            <div class="price">${esc(showModemPrices ? mModem : mPay)}</div>
            <div class="period">Monthly</div>
          </div>
          <div class="plan-card ${period === "yearly" ? "selected" : ""}" data-period="yearly">
            <div class="price">${esc(showModemPrices ? yModem : yPay)}</div>
            <div class="period">Yearly · save more</div>
          </div>
        </div>
        <p class="lead" style="margin-top:14px;text-align:center;font-weight:700;color:var(--accent-dim)">${esc(priceShow)}</p>
        ${state.devices.length > 1 ? `<div class="field"><label>Which device?</label>
          <select id="sub-pid">${state.devices.map((d) =>
            `<option value="${esc(d.id)}" ${d.id === pid ? "selected" : ""}>${esc(d.name || d.id)}</option>`).join("")}
          </select></div>` : `<input type="hidden" id="sub-pid" value="${esc(pid)}">`}
        ${!state.user ? `<p class="lead">Opening the app… then you can subscribe for a linked device.</p>` : ""}
        ${state.user && !modemOk && !paypalOk ? `<p class="lead">Payments are being prepared for this mode. Please check back shortly.</p>` : ""}
        ${state.user && paypalOk ? `<div id="paypal-sub-slot" class="paypal-slot"></div>
          <p class="lead" style="font-size:0.82rem;margin-top:4px">Automatic renewal every period.</p>` : ""}
        ${state.user && modemOk ? `<button type="button" class="btn btn-gold btn-pay" id="pay-modem">Pay with Modem Pay</button>
          <p class="lead" style="font-size:0.82rem;margin-top:4px">Buys ${period === "yearly" ? "365" : "30"} days. We remind you before it ends.</p>` : ""}
        <button type="button" class="btn btn-secondary" id="maybe-later">Maybe later</button>
        <p class="lead" style="font-size:0.8rem;margin-top:16px">
          <a class="link" href="./legal/refund.html" target="_blank" rel="noopener">Refund note</a>
          · <a class="link" href="./legal/terms.html" target="_blank" rel="noopener">Terms</a>
        </p>
      </div>`;

    app.querySelectorAll(".plan-card").forEach((el) => {
      el.addEventListener("click", () => {
        state.selectedPlan.period = el.dataset.period;
        renderSubscribe(params);
      });
    });
    const chosenPid = () => ($("#sub-pid") && $("#sub-pid").value) || pid;

    if (paid) {
      const banner = $("#pay-pending");
      const checkBtn = $("#check-pro");
      const pollPro = async () => {
        const st = await refreshSubscriptionStatus();
        const ok = (st.devices || []).some((d) => d.you_are_pro && (!pid || d.id === pid));
        if (ok || st.any_pro) {
          if (banner) banner.textContent = "Pro is on. Welcome.";
          cacheProLocal(st);
          setTimeout(() => setRoute("devices"), 800);
          return true;
        }
        if (banner) banner.textContent = "Payment received, activating… still confirming.";
        return false;
      };
      if (checkBtn) checkBtn.onclick = () => pollPro();
      (async () => {
        for (let i = 0; i < 12; i++) {
          if (await pollPro()) return;
          await sleep(2500);
        }
        if (banner) {
          banner.textContent = "Activation is taking longer than usual. Tap Check again.";
        }
      })();
    }

    if (state.user && paypalOk) {
      const ensurePid = () => {
        if (!chosenPid()) { toast("Link a device first", "warn"); setRoute("add"); return false; }
        return true;
      };
      if (ensurePid()) {
        mountPaypalSubscribe("paypal-sub-slot", chosenPid(), period).catch((err) => {
          toast(err.message || "PayPal is not available yet", "warn");
        });
      }
    }
    const payModem = $("#pay-modem");
    if (payModem) payModem.onclick = () => {
      try {
        if (!chosenPid()) { toast("Link a device first", "warn"); setRoute("add"); return; }
        startModemSubscribe(chosenPid(), period);
      } catch (err) { toast(err.message || "Could not start Modem Pay", "error"); }
    };
    $("#maybe-later").onclick = () => {
      sessionStorage.setItem("ruju_maybe_later", "1");
      setRoute("devices");
    };
    app.querySelectorAll("[data-renew]").forEach((btn) => {
      btn.onclick = () => {
        const id = btn.getAttribute("data-renew");
        try {
          if (modemOk) startModemSubscribe(id, "monthly");
          else mountPaypalSubscribe("paypal-sub-slot", id, "monthly");
        } catch (err) { toast(err.message, "error"); }
      };
    });
  }

  async function renderPayments() {
    screenTitle.textContent = MAIN_TITLES.payments;
    app.innerHTML = `<div class="screen empty">Loading…</div>`;
    try {
      await loadPayments();
    } catch (err) {
      app.innerHTML = `<div class="screen empty">${esc(err.message)}</div>`;
      return;
    }
    if (!state.payments.length) {
      app.innerHTML = `<div class="screen"><div class="empty">No payments yet.</div></div>`;
      return;
    }
    const rows = state.payments
      .map((p) => {
        const amt = p.amount != null ? p.amount + (p.currency ? " " + p.currency : "") : "—";
        return `<div class="row"><span>${esc(p.description || p.device_name || p.id || "Payment")}<br>
          <small style="color:var(--muted)">${esc(fmtDate(p.created_at || p.date))}</small></span>
          <span>${esc(amt)}<br><small>${esc(p.status || "")}</small></span></div>`;
      })
      .join("");
    app.innerHTML = `<div class="screen"><div class="card pay-list">${rows}</div></div>`;
  }

  function renderProfile() {
    screenTitle.textContent = MAIN_TITLES.profile;
    const u = state.user || {};
    app.innerHTML = `
      <div class="screen">
        <p class="lead">No email or password — this phone keeps your linked devices. Link a player with its claim code.</p>
        <form id="prof-form">
          <div class="field"><label>Display name</label><input name="name" value="${esc(u.name || "Guest")}" maxlength="80"></div>
          <div class="field"><label>Country</label><input name="country" value="${esc(u.country || "")}"></div>
          <div class="field"><label>Address</label><textarea name="address" rows="2">${esc(u.address || "")}</textarea></div>
          <button type="submit" class="btn btn-primary">Save changes</button>
        </form>
        <div class="profile-section">
          <h3>Account</h3>
          <div class="help-list">
            <a href="#/payments">Payment history</a>
            <a href="#/subscribe">Subscribe / Pro</a>
            <a href="#/help">Help</a>
          </div>
        </div>
        <div class="profile-section">
          <h3>Help &amp; legal</h3>
          <div class="help-list">
            <a href="mailto:support@ruju.app">Contact support</a>
            <a href="./legal/privacy.html" target="_blank" rel="noopener">Privacy policy</a>
            <a href="./legal/terms.html" target="_blank" rel="noopener">Terms of service</a>
            <a href="./legal/refund.html" target="_blank" rel="noopener">Refund policy</a>
          </div>
        </div>
        <button type="button" class="btn btn-secondary" id="reset-phone-btn" style="margin-top:24px">Start fresh on this phone</button>
        <p class="meta" style="margin-top:8px">Clears this phone’s app session. You can link devices again with their claim codes.</p>
        <p class="meta" style="margin-top:16px">App version ${esc(APP_VERSION)}</p>
      </div>`;
    $("#prof-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const data = await api("/api/user/me", { method: "PATCH", body: formData(e.target) });
        state.user = data.user || state.user;
        cacheUserLocal(state.user);
        toast("Profile updated.", "ok");
      } catch (err) {
        toast(err.message, "error");
      }
    });
    $("#reset-phone-btn").addEventListener("click", async () => {
      if (!confirm("Start fresh on this phone? Linked devices stay on the player; you will need the claim code to manage them here again.")) return;
      try {
        await api("/api/user/logout", { method: "POST" });
      } catch (_) { /* noop */ }
      clearSession();
      state.devices = [];
      cacheDevicesLocal([]);
      try {
        await openGuestSession();
        setNavVisible(true);
        toast("Ready. Link a device when you want.", "ok");
        setRoute("devices");
      } catch (err) {
        toast(err.message, "error");
        setRoute("devices");
        render();
      }
    });
  }

  /* ---------- boot & router ---------- */

  function maybeGoClaim() {
    const c = claimFromStorage();
    if (c.code) setRoute("add");
  }

  async function render() {
    const { view, params } = parseRoute();
    // Open access: no email/password. Ensure a guest (or existing) session.
    if (!state.user) {
      setNavVisible(false);
      app.innerHTML = `<div class="screen empty">Opening Ruju…</div>`;
      const ok = await ensureOpenAccess();
      if (!ok) {
        app.innerHTML = `<div class="screen empty">Could not open the app. Check your connection and refresh.</div>`;
        return;
      }
    }
    if (AUTH_VIEWS.has(view)) {
      setNavVisible(true);
      redirectAwayFromAuth();
      return;
    }
    const authed = Boolean(state.user);
    setNavVisible(authed);
    if (authed) syncNav(view);

    // First open each session: show subscription unless Pro or Maybe later.
    if (authed && (view === "devices" || view === "")
        && sessionStorage.getItem("ruju_maybe_later") !== "1"
        && sessionStorage.getItem("ruju_sub_checked") !== "1") {
      sessionStorage.setItem("ruju_sub_checked", "1");
      goHomeOrSubscribe();
      return;
    }

    if (authed && view !== "add" && view !== "help" && view !== "profile") {
      try {
        if (!state.devices.length) await loadDevices();
      } catch (_) {}
      if (requireLinkedDevice(view)) {
        if (view !== "add") {
          renderAdd();
          return;
        }
      }
    }

    switch (view) {
      case "add": renderAdd(); break;
      case "worship": await renderWorship(); break;
      case "adhan": await renderAdhanSettings(params); break;
      case "salawat": await renderSalawatSettings(params); break;
      case "azkar": await renderAzkarSettings(params); break;
      case "azkar-read": await renderAzkarReader(params); break;
      case "hadith": await renderHadithSettings(params); break;
      case "hadith-read": await renderHadithReader(params); break;
      case "device-settings": await renderDeviceSettings(params); break;
      case "subscribe": await renderSubscribe(params); break;
      case "payments": await renderPayments(); break;
      case "profile": renderProfile(); break;
      case "help": renderHelp(); break;
      case "quran": await renderQuranHub(); break;
      case "device": await renderDeviceHub(); break;
      case "tasbih": await renderTasbih(); break;
      case "hijri": await renderHijri(); break;
      case "worship-features": await renderWorshipFeatures(); break;
      case "daily-ayah": await renderDailyAyah(); break;
      case "daily-dua": await renderDailyDua(); break;
      case "names99": await renderNames99(); break;
      case "songs": await renderSongsLibrary(); break;
      case "quran-tools": await renderQuranTools(); break;
      case "qibla": await renderQibla(); break;
      case "prayer-log": await renderPrayerLog(); break;
      case "zakat": renderZakat(); break;
      case "devices":
      default: await renderDevices(); break;
    }
  }

  async function renderWorship() {
    screenTitle.textContent = MAIN_TITLES.worship;
    try {
      if (!state.devices.length) await loadDevices();
    } catch (err) {
      app.innerHTML = `<div class="screen empty">${esc(err.message)}</div>`;
      return;
    }
    const pid = primaryPid();
    const devSection = state.devices.length ? `
      <p class="lead">Per-device Adhan &amp; reminders (sent on next check-in).</p>
      ${state.devices.map((d) => `
        <article class="card">
          <h2>${esc(d.name || d.id)}</h2>
          <div class="btn-row">
            <button type="button" class="btn btn-primary" data-adhan="${esc(d.id)}">Adhan</button>
            <button type="button" class="btn btn-secondary" data-salawat="${esc(d.id)}">Salawat</button>
            <button type="button" class="btn btn-secondary" data-azkar="${esc(d.id)}">Azkar</button>
            <button type="button" class="btn btn-secondary" data-hadith="${esc(d.id)}">Hadith</button>
            <button type="button" class="btn btn-secondary" data-device="${esc(d.id)}">Device UI</button>
          </div>
        </article>`).join("")}` : `
      <p class="lead">Connect a device to sync Adhan &amp; Azkar to your player.</p>
      <button type="button" class="btn btn-primary" id="w-add">Add device</button>`;

    app.innerHTML = `
      <div class="screen">
        <button type="button" class="btn btn-secondary btn-lg" id="worship-silent">Silent for 1 hour</button>
        <div class="hub-grid" style="margin-top:12px">
          <button type="button" class="hub-btn" data-go="tasbih">Tasbih<span class="sub">Local counter &amp; history</span></button>
          <button type="button" class="hub-btn" data-go="hijri">Hijri calendar<span class="sub">Date adjust ±2 days</span></button>
          <button type="button" class="hub-btn" data-go="prayer-log">Prayer tracker<span class="sub">Mark today's prayers</span></button>
          <button type="button" class="hub-btn" data-go="qibla">Qibla<span class="sub">Compass or bearing</span></button>
          <button type="button" class="hub-btn" data-go="zakat">Zakat calculator<span class="sub">Estimate — confirm with a scholar</span></button>
          <button type="button" class="hub-btn" data-go="worship-features">Friday, Ramadan &amp; fasting<span class="sub">Companion sync</span></button>
          <button type="button" class="hub-btn" data-go="azkar-read">Adhkar player<span class="sub">Listen on phone</span></button>
          <button type="button" class="hub-btn" data-go="songs">Songs<span class="sub">Audio library</span></button>
        </div>
        <div style="margin-top:18px">${devSection}</div>
      </div>`;
    const wadd = $("#w-add");
    if (wadd) wadd.onclick = () => setRoute("add");
    const sil = $("#worship-silent");
    if (sil) sil.onclick = () => silentForHour(pid);
    app.querySelectorAll("[data-go]").forEach((btn) => {
      btn.onclick = () => setRoute(btn.dataset.go);
    });
    app.querySelectorAll("[data-adhan]").forEach((btn) => {
      btn.onclick = () => setRoute("adhan", new URLSearchParams({ pid: btn.dataset.adhan }));
    });
    app.querySelectorAll("[data-salawat]").forEach((btn) => {
      btn.onclick = () => setRoute("salawat", new URLSearchParams({ pid: btn.dataset.salawat }));
    });
    app.querySelectorAll("[data-azkar]").forEach((btn) => {
      btn.onclick = () => setRoute("azkar", new URLSearchParams({ pid: btn.dataset.azkar }));
    });
    app.querySelectorAll("[data-hadith]").forEach((btn) => {
      btn.onclick = () => setRoute("hadith", new URLSearchParams({ pid: btn.dataset.hadith }));
    });
    app.querySelectorAll("[data-device]").forEach((btn) => {
      btn.onclick = () => setRoute("device-settings", new URLSearchParams({ pid: btn.dataset.device }));
    });
  }

  async function renderDeviceSettings(params) {
    screenTitle.textContent = MAIN_TITLES["device-settings"];
    const pid = (params && params.get("pid")) || (state.devices[0] && state.devices[0].id) || "";
    if (!pid) {
      app.innerHTML = `<div class="screen empty">Pick a device first.</div>`;
      return;
    }
    app.innerHTML = `<div class="screen empty">Loading device settings…</div>`;
    let companion;
    try {
      const data = await api("/api/user/devices/" + encodeURIComponent(pid) + "/companion");
      companion = data.companion || {};
    } catch (err) {
      app.innerHTML = `<div class="screen empty">${esc(err.message)}</div>`;
      return;
    }
    const ui = companion.ui || {};
    const permanentSet = new Set(
      Array.isArray(companion.ui_permanent) && companion.ui_permanent.length
        ? companion.ui_permanent.map((x) => String(x).toLowerCase())
        : UI_MENU_PERMANENT,
    );
    const availableOpt = new Set(
      Array.isArray(companion.ui_available) && companion.ui_available.length
        ? companion.ui_available.map((x) => String(x).toLowerCase())
        : UI_MENU_META.filter((m) => !m.permanent).map((m) => m.id),
    );
    let menu = Array.isArray(ui.menu) && ui.menu.length ? ui.menu.slice() : UI_MENU_DEFAULT.slice();
    const hidden = new Set(Array.isArray(ui.hidden) ? ui.hidden.map((x) => String(x).toLowerCase()) : []);
    // Ensure permanent keys are present and never hidden.
    permanentSet.forEach((id) => {
      hidden.delete(id);
      if (!menu.includes(id)) menu.push(id);
    });
    // Offer optional screens that exist in catalog + admin allows (append if missing).
    UI_MENU_META.forEach((m) => {
      if (m.permanent) return;
      if (!availableOpt.has(m.id)) return;
      if (!menu.includes(m.id)) {
        menu.push(m.id);
        hidden.add(m.id); // off by default until user enables
      }
    });
    // Drop optional keys admin disabled (keep permanent).
    menu = menu.filter((id) => permanentSet.has(id) || availableOpt.has(id));
    // Quran / Ustaz first-ish, Settings always last (matches device carousel).
    {
      const rest = menu.filter((id) => id !== "quran" && id !== "ustaz" && id !== "settings");
      const ordered = [];
      if (menu.includes("quran")) ordered.push("quran");
      if (menu.includes("ustaz")) ordered.push("ustaz");
      ordered.push(...rest);
      if (menu.includes("settings")) ordered.push("settings");
      menu = ordered;
    }
    const start = String(ui.start || "home").toLowerCase();
    const brightness = ui.brightness != null ? Number(ui.brightness) : 100;
    const volume = ui.volume != null ? Number(ui.volume) : -1;
    const time24 = ui.time24 != null ? Number(ui.time24) : 1;
    const lang = String(ui.lang || "en");
    let companionVer = companion.companion_version != null ? Number(companion.companion_version) : 0;
    let appliedVer = companion.companion_applied_version != null
      ? Number(companion.companion_applied_version) : 0;
    let appliedAt = companion.companion_applied_at != null
      ? Number(companion.companion_applied_at) : 0;
    const deviceRow = (state.devices || []).find((d) => d.id === pid) || {};
    const deviceIsPro = String(deviceRow.plan || "") === "pro";
    let syncPollTimer = null;

    function syncStatusText() {
      if (appliedVer > 0 && appliedVer >= companionVer) {
        const when = appliedAt ? new Date(appliedAt * 1000).toLocaleString() : "";
        return "Applied on device" + (when ? " · " + when : "") + " · companion v" + appliedVer;
      }
      if (companionVer > 0) {
        return "Waiting for device · companion v" + companionVer
          + (appliedVer ? " (device has v" + appliedVer + ")" : "")
          + " · usually under a minute when online";
      }
      return "Save to sync screens to this device";
    }

    function stopSyncPoll() {
      if (syncPollTimer) {
        clearInterval(syncPollTimer);
        syncPollTimer = null;
      }
    }

    async function refreshAppliedStatus() {
      try {
        const data = await api("/api/user/devices/" + encodeURIComponent(pid) + "/companion", {
          wake: false, wakeOverlay: false,
        });
        const c = data.companion || {};
        companionVer = c.companion_version != null ? Number(c.companion_version) : companionVer;
        appliedVer = c.companion_applied_version != null ? Number(c.companion_applied_version) : appliedVer;
        appliedAt = c.companion_applied_at != null ? Number(c.companion_applied_at) : appliedAt;
        const el = $("#ui-sync-status");
        if (el) {
          el.textContent = syncStatusText();
          el.classList.toggle("sync-ok", appliedVer > 0 && appliedVer >= companionVer);
        }
        if (appliedVer > 0 && appliedVer >= companionVer) stopSyncPoll();
      } catch (_) { /* ignore */ }
    }

    function menuRowsHtml() {
      return menu.map((id, idx) => {
        const meta = UI_MENU_META.find((m) => m.id === id) || { id, label: id, icon: "·", desc: "" };
        const isPerm = permanentSet.has(id) || !!meta.permanent;
        const vis = isPerm || !hidden.has(id);
        const proBadge = meta.pro
          ? `<span class="screen-pro-badge">Pro</span>`
          : "";
        const lockNote = isPerm
          ? `<span class="screen-lock">Always on</span>`
          : "";
        return `
          <div class="screen-row card" data-menu-id="${esc(id)}">
            <div class="screen-row-main">
              <span class="screen-icon" aria-hidden="true">${esc(meta.icon || "·")}</span>
              <div class="screen-copy">
                <div class="screen-title-row">
                  <strong>${esc(meta.label || id)}</strong>
                  ${proBadge}
                  ${lockNote}
                </div>
                <p class="screen-desc">${esc(meta.desc || "")}</p>
              </div>
              <label class="screen-switch" title="${isPerm ? "Always on" : "Show on device"}">
                <input type="checkbox" class="menu-vis" data-id="${esc(id)}"
                  ${vis ? "checked" : ""} ${isPerm ? "disabled" : ""}>
                <span class="screen-switch-ui"></span>
              </label>
            </div>
            <div class="btn-row screen-order">
              <button type="button" class="btn btn-sm btn-secondary menu-up" data-idx="${idx}" ${idx === 0 ? "disabled" : ""}>Up</button>
              <button type="button" class="btn btn-sm btn-secondary menu-down" data-idx="${idx}"
                ${idx >= menu.length - 1 ? "disabled" : ""}>Down</button>
            </div>
          </div>`;
      }).join("");
    }

    function paint() {
      const wrap = $("#dev-menu-list");
      if (!wrap) return;
      wrap.innerHTML = menuRowsHtml();
      wrap.querySelectorAll(".menu-vis").forEach((cb) => {
        cb.onchange = () => {
          if (permanentSet.has(cb.dataset.id)) {
            cb.checked = true;
            hidden.delete(cb.dataset.id);
            return;
          }
          if (cb.checked) hidden.delete(cb.dataset.id);
          else hidden.add(cb.dataset.id);
        };
      });
      wrap.querySelectorAll(".menu-up").forEach((btn) => {
        btn.onclick = () => {
          const i = Number(btn.dataset.idx);
          if (i > 0) {
            const t = menu[i - 1];
            menu[i - 1] = menu[i];
            menu[i] = t;
            paint();
          }
        };
      });
      wrap.querySelectorAll(".menu-down").forEach((btn) => {
        btn.onclick = () => {
          const i = Number(btn.dataset.idx);
          if (i < menu.length - 1) {
            const t = menu[i + 1];
            menu[i + 1] = menu[i];
            menu[i] = t;
            paint();
          }
        };
      });
    }

    const startOpts = UI_START_OPTIONS.map((o) =>
      `<option value="${esc(o.id)}" ${start === o.id ? "selected" : ""}>${esc(o.label)}</option>`).join("");

    const lightOn = companion.light != null ? Number(companion.light) : 1;

    app.innerHTML = `
      <div class="screen">
        <p class="lead">Personalise this device. Settings sync within about a minute when online.</p>
        <div class="card" id="tz-card">
          <h2>Device time zone</h2>
          <p class="meta" id="tz-status">Loading…</p>
          <label class="field row"><input type="radio" name="tz-mode" value="auto" checked> Automatic (from this phone/laptop)</label>
          <label class="field row"><input type="radio" name="tz-mode" value="manual"> Manual</label>
          <div class="field" id="tz-manual-wrap" style="display:none">
            <label>Time zone</label>
            <select id="tz-iana">
              <option value="Africa/Banjul">Africa/Banjul (UTC+0)</option>
              <option value="Asia/Kolkata">Asia/Kolkata (UTC+5:30)</option>
              <option value="Asia/Kathmandu">Asia/Kathmandu (UTC+5:45)</option>
              <option value="America/New_York">America/New_York (DST)</option>
              <option value="Europe/London">Europe/London (DST)</option>
              <option value="Asia/Dubai">Asia/Dubai (UTC+4)</option>
            </select>
            <p class="meta">The server converts this to a device offset (never sends the city name to the player).</p>
          </div>
          <button type="button" class="btn btn-secondary" id="tz-save">Save time zone</button>
        </div>
        <div class="card" id="wifi-card"><p class="meta">Loading Wi-Fi…</p></div>
        <div class="card">
          <h2>Light</h2>
          <label class="field row"><input type="checkbox" id="dev-light" ${lightOn ? "checked" : ""}> LED On</label>
          <p class="meta">Off means fully dark — no blink. Newest change (app or device) wins.</p>
          <button type="button" class="btn btn-secondary" id="light-save">Save light</button>
        </div>
        <div class="field"><label>Start screen</label>
          <select id="ui-start">${startOpts}</select></div>
        <section class="device-screens" aria-labelledby="dev-screens-title">
          <div class="device-screens-head">
            <h2 id="dev-screens-title">Device screens</h2>
            <p class="lead">Home, Quran, Ustaz and Settings are always on. Optional screens start off — turn them on for this device. Order: Home → Quran → Ustaz → your picks → Settings.</p>
            <p class="meta" id="ui-sync-status">${esc(syncStatusText())}</p>
            ${deviceIsPro ? "" : `<p class="meta">Pro screens can stay on; without Pro the player shows the existing Pro QR when opened.</p>`}
          </div>
          <div id="dev-menu-list">${menuRowsHtml()}</div>
          <p class="meta" style="margin-top:8px">Not built yet on the player: Ramadan guidance, Hajj / Umrah guidance.</p>
          <button type="button" class="btn btn-primary" id="ui-screens-save">Save device screens</button>
        </section>
        <div class="field"><label>Screen brightness</label>
          <input type="range" id="ui-bright" min="10" max="100" value="${esc(String(brightness))}">
          <span id="ui-bright-lbl">${esc(String(brightness))}%</span></div>
        <div class="field"><label>Default volume</label>
          <input type="range" id="ui-vol" min="-1" max="100" value="${esc(String(volume))}">
          <span id="ui-vol-lbl">${volume < 0 ? "Use device" : esc(String(volume)) + "%"}</span>
          <p class="lead" style="font-size:0.75rem;margin-top:4px">−1 leaves volume unchanged on the player.</p></div>
        <label class="field row"><input type="checkbox" id="ui-time24" ${time24 ? "checked" : ""}> 24-hour clock</label>
        <div class="field"><label>Language</label>
          <input id="ui-lang" value="${esc(lang)}" maxlength="8" disabled>
          <p class="lead" style="font-size:0.75rem;margin-top:4px">English only for now; stored for future use.</p></div>
        <button type="button" class="btn btn-primary" id="ui-save">Save display settings</button>
        <button type="button" class="btn btn-secondary" id="ui-copy" style="margin-top:8px">Copy to my other devices</button>
        <p id="ui-status" class="lead" style="font-size:0.8rem;margin-top:12px"></p>
        <a class="link link-block" href="#/devices">Back to Home</a>
      </div>`;

    const syncTzUi = (w) => {
      const st = $("#tz-status");
      if (!st) return;
      const mode = String((w && w.timezone_mode) || "auto");
      const posix = (w && w.timezone) || "—";
      const iana = (w && w.timezone_iana) || "";
      st.textContent = "Device time zone: " + posix
        + (iana ? " (" + iana + ")" : "")
        + " · mode " + mode;
      app.querySelectorAll('input[name="tz-mode"]').forEach((r) => {
        r.checked = r.value === mode;
      });
      const wrap = $("#tz-manual-wrap");
      if (wrap) wrap.style.display = mode === "manual" ? "" : "none";
      const sel = $("#tz-iana");
      if (sel && iana) {
        const opt = Array.from(sel.options).find((o) => o.value === iana);
        if (opt) sel.value = iana;
      }
    };
    app.querySelectorAll('input[name="tz-mode"]').forEach((r) => {
      r.onchange = () => {
        const wrap = $("#tz-manual-wrap");
        if (wrap) wrap.style.display = r.value === "manual" && r.checked ? "" : "none";
        if (r.value === "auto" && r.checked) {
          const wrap2 = $("#tz-manual-wrap");
          if (wrap2) wrap2.style.display = "none";
        }
        if (r.value === "manual" && r.checked) {
          const wrap2 = $("#tz-manual-wrap");
          if (wrap2) wrap2.style.display = "";
        }
      };
    });
    const tzSave = $("#tz-save");
    if (tzSave) {
      tzSave.onclick = async () => {
        const modeEl = app.querySelector('input[name="tz-mode"]:checked');
        const mode = modeEl ? modeEl.value : "auto";
        setBusy(tzSave, true, "Saving…");
        try {
          let res;
          if (mode === "manual") {
            const iana = ($("#tz-iana") && $("#tz-iana").value) || "";
            // Approximate offset from a Date in that zone via Intl
            let off = -new Date().getTimezoneOffset();
            try {
              const fmt = new Intl.DateTimeFormat("en-US", { timeZone: iana, timeZoneName: "shortOffset" });
              const parts = fmt.formatToParts(new Date());
              const raw = (parts.find((p) => p.type === "timeZoneName") || {}).value || "";
              const m = raw.match(/GMT([+-])(\d{1,2})(?::?(\d{2}))?/i);
              if (m) {
                const sign = m[1] === "-" ? -1 : 1;
                off = sign * (Number(m[2]) * 60 + Number(m[3] || 0));
              }
            } catch (_) {}
            res = await syncPhoneTimeToDevices({ mode: "manual", iana, utc_offset_min: off, pid, skipGeo: true });
          } else {
            res = await syncPhoneTimeToDevices({ mode: "auto", pid });
          }
          setBusy(tzSave, false);
          if (res && res.changed && res.changed.length) {
            toast("Time zone updated on device (" + res.timezone_posix + ").", "ok");
          } else {
            toast("Time zone saved (" + ((res && res.timezone_posix) || "") + ").", "ok");
          }
          syncTzUi({
            timezone: res && res.timezone_posix,
            timezone_iana: res && res.timezone_iana,
            timezone_mode: mode,
          });
        } catch (err) {
          setBusy(tzSave, false);
          toast(err.message || "Time zone save failed", "error");
        }
      };
    }

    (async () => {
      const card = $("#wifi-card");
      if (!card) return;
      try {
        const w = await api("/api/user/devices/" + encodeURIComponent(pid) + "/wifi");
        syncTzUi(w);
        const st = String(w.status || "offline");
        const label = st === "online" ? "Online" : st === "no_internet" ? "No internet" : "Not connected";
        const seen = w.last_seen_at ? new Date(w.last_seen_at).toLocaleString() : "—";
        const rssi = w.rssi != null ? (w.rssi + " dBm") : "—";
        if (!w.can_control) {
          card.innerHTML = `
            <h2>Wi-Fi</h2>
            <p><strong>${esc(w.ssid || "—")}</strong> · ${esc(label)}</p>
            <p class="meta">Signal ${esc(rssi)} · Last seen ${esc(seen)}</p>
            <p class="lead">Device is offline or has no internet. On the player: Settings → Wi-Fi → Change Wi-Fi or Saved networks. Hold Back (KEY4) at power-on for the phone setup portal.</p>`;
          return;
        }
        card.innerHTML = `
          <h2>Wi-Fi</h2>
          <p><strong>${esc(w.ssid || "—")}</strong> · ${esc(label)}</p>
          <p class="meta">Signal ${esc(rssi)} · Last seen ${esc(seen)}</p>
          <div class="field"><label>Switch to saved / known SSID</label>
            <input id="wifi-ssid" maxlength="32" placeholder="${esc(w.ssid || "Network name")}" value=""></div>
          <div class="field"><label>Password (only for Add new — sent once over HTTPS)</label>
            <input id="wifi-pass" type="password" maxlength="64" autocomplete="new-password"></div>
          <div class="btn-row" style="flex-wrap:wrap;gap:8px;margin-top:8px">
            <button type="button" class="btn btn-secondary" id="wifi-switch">Switch to saved network</button>
            <button type="button" class="btn btn-secondary" id="wifi-add">Add new network</button>
            <button type="button" class="btn btn-secondary" id="wifi-disc">Disconnect</button>
          </div>
          <p id="wifi-msg" class="meta" style="margin-top:8px"></p>`;
        const sendWifi = async (op) => {
          const msg = $("#wifi-msg");
          const ssid = ($("#wifi-ssid") && $("#wifi-ssid").value || "").trim();
          const password = ($("#wifi-pass") && $("#wifi-pass").value) || "";
          if (op === "disconnect") {
            if (!confirm("The device will go offline. Reconnect it using the device's Wi-Fi settings.")) return;
          }
          if ((op === "switch" || op === "add") && !ssid) {
            toast("Enter a network name.", "error");
            return;
          }
          if (op === "add" && !password) {
            toast("Password required to add a network.", "error");
            return;
          }
          if (msg) msg.textContent = "Sending…";
          try {
            await api("/api/user/devices/" + encodeURIComponent(pid) + "/wifi", {
              method: "POST",
              body: { op, ssid, password: op === "disconnect" ? "" : password },
            });
            if ($("#wifi-pass")) $("#wifi-pass").value = "";
            if (msg) {
              msg.textContent = op === "disconnect"
                ? "Disconnect queued. Device will go offline on next check-in."
                : "Queued. Device tries the network on next check-in; if no internet in 45s it returns to the previous one.";
            }
            toast("Wi-Fi command sent.", "ok");
          } catch (err) {
            if (msg) msg.textContent = "";
            toast(err.message, "error");
          }
        };
        const sw = $("#wifi-switch");
        const ad = $("#wifi-add");
        const dc = $("#wifi-disc");
        if (sw) sw.onclick = () => sendWifi("switch");
        if (ad) ad.onclick = () => sendWifi("add");
        if (dc) dc.onclick = () => sendWifi("disconnect");
      } catch (err) {
        card.innerHTML = `<h2>Wi-Fi</h2><p class="meta">${esc(err.message)}</p>`;
      }
    })();

    $("#light-save").onclick = async () => {
      try {
        await saveCompanionPatch(pid, {
          light: $("#dev-light").checked ? 1 : 0,
          light_ts: Math.floor(Date.now() / 1000),
        }, $("#light-save"), "Light saved. Sent to device on next check-in.");
      } catch (err) {
        toast(err.message, "error");
      }
    };

    paint();
    $("#ui-bright").oninput = (e) => { $("#ui-bright-lbl").textContent = e.target.value + "%"; };
    $("#ui-vol").oninput = (e) => {
      const v = Number(e.target.value);
      $("#ui-vol-lbl").textContent = v < 0 ? "Use device" : v + "%";
    };

    async function saveUiPatch(extraStatusEl) {
      permanentSet.forEach((id) => hidden.delete(id));
      const patch = {
        ui: {
          start: $("#ui-start").value,
          menu: menu.slice(),
          hidden: [...hidden].filter((id) => !permanentSet.has(id)),
          brightness: Number($("#ui-bright").value),
          volume: Number($("#ui-vol").value),
          time24: $("#ui-time24").checked ? 1 : 0,
          lang: ($("#ui-lang").value || "en").trim().slice(0, 8) || "en",
        },
      };
      $("#ui-status").textContent = "Saving…";
      if (extraStatusEl) extraStatusEl.textContent = "Saving…";
      const data = await api("/api/user/devices/" + encodeURIComponent(pid) + "/companion", {
        method: "PATCH",
        body: { companion: patch },
      });
      const c = data.companion || {};
      companionVer = c.companion_version != null ? Number(c.companion_version) : companionVer;
      appliedVer = c.companion_applied_version != null ? Number(c.companion_applied_version) : appliedVer;
      appliedAt = c.companion_applied_at != null ? Number(c.companion_applied_at) : appliedAt;
      const msg = syncStatusText();
      $("#ui-status").textContent = data.sent_to_device
        ? "Saved. " + msg
        : "Saved.";
      const syncEl = $("#ui-sync-status");
      if (syncEl) {
        syncEl.textContent = msg;
        syncEl.classList.toggle("sync-ok", appliedVer > 0 && appliedVer >= companionVer);
      }
      if (extraStatusEl) extraStatusEl.textContent = msg;
      stopSyncPoll();
      if (!(appliedVer > 0 && appliedVer >= companionVer)) {
        syncPollTimer = setInterval(refreshAppliedStatus, 12000);
        setTimeout(refreshAppliedStatus, 4000);
      }
      return data;
    }

    const screensSave = $("#ui-screens-save");
    if (screensSave) {
      screensSave.onclick = async () => {
        setBusy(screensSave, true, "Saving…");
        try {
          await saveUiPatch($("#ui-sync-status"));
          setBusy(screensSave, false);
          toast("Device screens saved.", "ok");
        } catch (err) {
          setBusy(screensSave, false);
          $("#ui-status").textContent = "";
          toast(err.message, "error");
        }
      };
    }
    // Keep polling while waiting for the device to confirm.
    if (!(appliedVer > 0 && appliedVer >= companionVer) && companionVer > 0) {
      syncPollTimer = setInterval(refreshAppliedStatus, 15000);
    }

    $("#ui-save").onclick = async () => {
      try {
        await saveUiPatch();
        toast("Device settings saved.", "ok");
      } catch (err) {
        $("#ui-status").textContent = "";
        toast(err.message, "error");
      }
    };

    $("#ui-copy").onclick = async () => {
      if (!confirm("Copy these device settings to all your other devices?")) return;
      $("#ui-status").textContent = "Copying…";
      try {
        const data = await api("/api/user/devices/" + encodeURIComponent(pid) + "/companion/copy", {
          method: "POST",
          body: { ui_only: true },
        });
        const n = data.count || (data.copied_to && data.copied_to.length) || 0;
        $("#ui-status").textContent = n
          ? "Copied to " + n + " other device(s). Each will sync on check-in."
          : "No other devices to copy to.";
        toast(n ? "Copied to other devices." : "Nothing to copy.", "ok");
      } catch (err) {
        $("#ui-status").textContent = "";
        toast(err.message, "error");
      }
    };
  }

  async function renderAdhanSettings(params) {
    screenTitle.textContent = MAIN_TITLES.adhan;
    const pid = (params && params.get("pid")) || (state.devices[0] && state.devices[0].id) || "";
    if (!pid) {
      app.innerHTML = `<div class="screen empty">Pick a device first.</div>`;
      return;
    }
    app.innerHTML = `<div class="screen empty">Loading Adhan settings…</div>`;
    let companion;
    try {
      const data = await api("/api/user/devices/" + encodeURIComponent(pid) + "/companion");
      companion = data.companion || {};
    } catch (err) {
      app.innerHTML = `<div class="screen empty">${esc(err.message)}</div>`;
      return;
    }
    const prayers = companion.prayers || {};
    const rows = PRAYER_NAMES.map((name) => {
      const p = prayers[name] || { on: 1, adj: 0, manual: null, voice: name === "fajr" ? "fajr" : "adhan" };
      const manual = p.manual || "";
      return `
        <div class="card" data-prayer="${name}">
          <h2 style="text-transform:capitalize">${name}</h2>
          <label class="field row"><input type="checkbox" name="on" ${p.on ? "checked" : ""}> Enabled</label>
          <div class="field"><label>Voice</label>
            <select name="voice">
              <option value="adhan" ${p.voice === "adhan" ? "selected" : ""}>Adhan</option>
              <option value="fajr" ${p.voice === "fajr" ? "selected" : ""}>Fajr</option>
            </select>
          </div>
          <div class="field"><label>Time</label>
            <select name="mode">
              <option value="auto" ${manual ? "" : "selected"}>Automatic</option>
              <option value="manual" ${manual ? "selected" : ""}>Manual</option>
            </select>
          </div>
          <div class="field"><label>+/− minutes (auto)</label>
            <input type="number" name="adj" min="-30" max="30" value="${esc(String(p.adj || 0))}">
          </div>
          <div class="field"><label>Manual time (HH:MM)</label>
            <input type="time" name="manual" value="${esc(manual || "")}">
          </div>
          <button type="button" class="btn btn-sm btn-secondary" data-reset>Reset to automatic</button>
        </div>`;
    }).join("");
    app.innerHTML = `
      <div class="screen">
        <p class="lead">Device ${esc(pid)}. Save sends settings on next check-in.</p>
        <div class="field"><label>Adhan volume</label>
          <input type="range" id="adhan-vol" min="5" max="100" value="${esc(String(companion.adhan_vol || 80))}">
          <span id="adhan-vol-lbl">${esc(String(companion.adhan_vol || 80))}%</span>
        </div>
        ${rows}
        <button type="button" class="btn btn-primary" id="adhan-save">Save</button>
        <p class="lead" id="adhan-status" style="font-size:0.85rem;margin-top:8px"></p>
        <a class="link link-block" href="#/worship">Back to Worship</a>
      </div>`;
    const vol = $("#adhan-vol");
    const volLbl = $("#adhan-vol-lbl");
    if (vol) vol.oninput = () => { volLbl.textContent = vol.value + "%"; };
    app.querySelectorAll("[data-reset]").forEach((btn) => {
      btn.onclick = () => {
        const card = btn.closest("[data-prayer]");
        card.querySelector('[name="mode"]').value = "auto";
        card.querySelector('[name="manual"]').value = "";
        card.querySelector('[name="adj"]').value = "0";
      };
    });
    $("#adhan-save").onclick = async () => {
      const btn = $("#adhan-save");
      setBusy(btn, true, "Saving…");
      const next = { prayers: {}, adhan_vol: Number(vol.value) || 80 };
      app.querySelectorAll("[data-prayer]").forEach((card) => {
        const name = card.dataset.prayer;
        const mode = card.querySelector('[name="mode"]').value;
        const manual = card.querySelector('[name="manual"]').value;
        next.prayers[name] = {
          on: card.querySelector('[name="on"]').checked ? 1 : 0,
          adj: Number(card.querySelector('[name="adj"]').value) || 0,
          manual: mode === "manual" && manual ? manual : null,
          voice: card.querySelector('[name="voice"]').value || "adhan",
        };
      });
      try {
        const data = await api("/api/user/devices/" + encodeURIComponent(pid) + "/companion", {
          method: "PATCH",
          body: { companion: next },
        });
        setBusy(btn, false);
        $("#adhan-status").textContent = data.sent_to_device
          ? "Saved. Sent to device on next check-in (companion v" + ((data.companion && data.companion.companion_version) || "") + ")."
          : "Saved.";
        toast("Adhan settings saved.", "ok");
      } catch (err) {
        setBusy(btn, false);
        toast(err.message, "error");
      }
    };
  }

  const SALAWAT_EVERY = [1, 5, 10, 15, 30, 60];
  const SALAWAT_DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

  async function renderSalawatSettings(params) {
    screenTitle.textContent = MAIN_TITLES.salawat;
    const pid = (params && params.get("pid")) || (state.devices[0] && state.devices[0].id) || "";
    if (!pid) {
      app.innerHTML = `<div class="screen empty">Pick a device first.</div>`;
      return;
    }
    app.innerHTML = `<div class="screen empty">Loading Salawat settings…</div>`;
    let companion;
    try {
      const cData = await api("/api/user/devices/" + encodeURIComponent(pid) + "/companion");
      companion = cData.companion || {};
    } catch (err) {
      app.innerHTML = `<div class="screen empty">${esc(err.message)}</div>`;
      return;
    }
    const sw = companion.salawat || { on: 1, every: 5, voice: "salawat", vol: 70, quiet: [22, 6], days: [1, 1, 1, 1, 1, 1, 1] };
    const every = Number(sw.every) || 5;
    const preset = SALAWAT_EVERY.includes(every) ? String(every) : "custom";
    const quiet = sw.quiet || [22, 6];
    const days = Array.isArray(sw.days) && sw.days.length >= 7 ? sw.days : [1, 1, 1, 1, 1, 1, 1];
    const dayBoxes = SALAWAT_DAYS.map((label, i) =>
      `<label class="field row"><input type="checkbox" name="day" data-day="${i}" ${days[i] ? "checked" : ""}> ${label}</label>`).join("");
    app.innerHTML = `
      <div class="screen">
        <p class="lead">Device ${esc(pid)}. Salawat is a free reminder — one short clip on a schedule (upload in Admin).</p>
        <label class="field row"><input type="checkbox" id="sw-on" ${sw.on ? "checked" : ""}> Salawat on</label>
        <div class="field"><label>Interval</label>
          <select id="sw-every-preset">
            ${SALAWAT_EVERY.map((n) => `<option value="${n}" ${preset === String(n) ? "selected" : ""}>Every ${n} min</option>`).join("")}
            <option value="custom" ${preset === "custom" ? "selected" : ""}>Custom</option>
          </select>
        </div>
        <div class="field" id="sw-custom-wrap" style="${preset === "custom" ? "" : "display:none"}">
          <label>Custom minutes (1–180)</label>
          <input type="number" id="sw-every-custom" min="1" max="180" value="${esc(String(every))}">
        </div>
        <div class="field"><label>Volume</label>
          <input type="range" id="sw-vol" min="5" max="100" value="${esc(String(sw.vol || 70))}">
          <span id="sw-vol-lbl">${esc(String(sw.vol || 70))}%</span>
        </div>
        <div class="field"><label>Quiet hours start</label>
          <input type="number" id="sw-qstart" min="0" max="23" value="${esc(String(quiet[0] ?? 22))}"></div>
        <div class="field"><label>Quiet hours end</label>
          <input type="number" id="sw-qend" min="0" max="23" value="${esc(String(quiet[1] ?? 6))}"></div>
        <div class="field"><label>Days</label>${dayBoxes}</div>
        <button type="button" class="btn btn-primary" id="sw-save">Save</button>
        <p class="lead" id="sw-status" style="font-size:0.85rem;margin-top:8px"></p>
        <a class="link link-block" href="#/worship">Back to Worship</a>
      </div>`;
    const presetEl = $("#sw-every-preset");
    const customWrap = $("#sw-custom-wrap");
    presetEl.onchange = () => { customWrap.style.display = presetEl.value === "custom" ? "" : "none"; };
    const vol = $("#sw-vol");
    const volLbl = $("#sw-vol-lbl");
    vol.oninput = () => { volLbl.textContent = vol.value + "%"; };
    $("#sw-save").onclick = async () => {
      const btn = $("#sw-save");
      setBusy(btn, true, "Saving…");
      let everyMin = Number(presetEl.value);
      if (presetEl.value === "custom") {
        everyMin = Number($("#sw-every-custom").value) || 5;
      }
      everyMin = Math.max(1, Math.min(180, everyMin));
      const dayArr = [];
      app.querySelectorAll("[data-day]").forEach((cb) => {
        dayArr.push(cb.checked ? 1 : 0);
      });
      const patch = {
        salawat: {
          on: $("#sw-on").checked ? 1 : 0,
          every: everyMin,
          voice: "salawat",
          vol: Number(vol.value) || 70,
          quiet: [Number($("#sw-qstart").value), Number($("#sw-qend").value)],
          days: dayArr,
        },
      };
      try {
        const data = await api("/api/user/devices/" + encodeURIComponent(pid) + "/companion", {
          method: "PATCH",
          body: { companion: patch },
        });
        setBusy(btn, false);
        $("#sw-status").textContent = data.sent_to_device
          ? "Saved. Device updates on next check-in."
          : "Saved.";
        toast("Salawat settings saved.", "ok");
      } catch (err) {
        setBusy(btn, false);
        toast(err.message, "error");
      }
    };
  }

  const AZKAR_SESSIONS = [
    ["morning", "Morning (after Fajr)"],
    ["afternoon", "Afternoon / Evening (after Asr)"],
    ["night", "Night (before sleep)"],
    ["waking", "Waking up"],
    ["general", "General (day & night)"],
    ["after_prayer", "After each prayer"],
  ];

  async function renderAzkarSettings(params) {
    screenTitle.textContent = MAIN_TITLES.azkar;
    const pid = (params && params.get("pid")) || (state.devices[0] && state.devices[0].id) || "";
    if (!pid) {
      app.innerHTML = `<div class="screen empty">Pick a device first.</div>`;
      return;
    }
    app.innerHTML = `<div class="screen empty">Loading Azkar settings…</div>`;
    const timedKeys = ["morning", "afternoon", "night", "waking"];
    let companion;
    const itemLists = {};
    try {
      const data = await api("/api/user/devices/" + encodeURIComponent(pid) + "/companion");
      companion = data.companion || {};
      await Promise.all(timedKeys.map(async (key) => {
        try {
          const d = await api("/api/user/azkar?session=" + encodeURIComponent(key));
          itemLists[key] = d.items || [];
        } catch (_) { itemLists[key] = []; }
      }));
    } catch (err) {
      app.innerHTML = `<div class="screen empty">${esc(err.message)}</div>`;
      return;
    }
    const az = companion.azkar || {};
    const sessBlock = (key, label) => {
      const raw = az[key];
      const sess = (raw && typeof raw === "object")
        ? raw
        : { on: raw ? 1 : 0, time: key === "waking" ? "05:30" : key === "morning" ? "06:30" : key === "afternoon" ? "16:30" : "21:30", item: 0, vol: 70 };
      const opts = (itemLists[key] || []).map((it) =>
        `<option value="${esc(String(it.id))}" ${Number(sess.item) === Number(it.id) ? "selected" : ""}>${esc((it.title || "Recording") + (it.reciter ? " — " + it.reciter : ""))}</option>`
      ).join("");
      return `<article class="card" style="margin-top:10px">
        <label class="field row"><input type="checkbox" data-az-on="${key}" ${sess.on ? "checked" : ""}> ${esc(label)} — play automatically</label>
        <label class="field">Time <input type="time" data-az-time="${key}" value="${esc(sess.time || "06:30")}"></label>
        <label class="field">Recording (one reciter)
          <select data-az-item="${key}"><option value="0">First in session</option>${opts}</select>
        </label>
        <label class="field">Volume <input type="range" min="5" max="100" data-az-vol="${key}" value="${esc(String(sess.vol || 70))}">
          <span data-az-vol-lbl="${key}">${esc(String(sess.vol || 70))}</span></label>
      </article>`;
    };
    app.innerHTML = `
      <div class="screen">
        <p class="lead">Device ${esc(pid)}. At each time below the player starts that session by itself (no AI). Adhan and the AI button stay first; if something else is playing, Adhkar waits.</p>
        ${sessBlock("morning", "Morning")}
        ${sessBlock("afternoon", "Evening")}
        ${sessBlock("night", "Night")}
        ${sessBlock("waking", "Waking up")}
        <button type="button" class="btn btn-primary" id="az-save" style="margin-top:12px">Save</button>
        <a class="link link-block" href="#/azkar-read?session=morning">Open Adhkar player</a>
        <p class="lead" id="az-status" style="font-size:0.85rem;margin-top:8px"></p>
        <a class="link link-block" href="#/worship">Back to Worship</a>
      </div>`;
    timedKeys.forEach((key) => {
      const range = app.querySelector('[data-az-vol="' + key + '"]');
      const lbl = app.querySelector('[data-az-vol-lbl="' + key + '"]');
      if (range && lbl) range.oninput = () => { lbl.textContent = range.value; };
    });
    $("#az-save").onclick = async () => {
      const btn = $("#az-save");
      setBusy(btn, true, "Saving…");
      const patchAz = { trigger: "time", speak: 1, count: 1, after_prayer: 0 };
      timedKeys.forEach((key) => {
        const on = app.querySelector('[data-az-on="' + key + '"]');
        const timeEl = app.querySelector('[data-az-time="' + key + '"]');
        const itemEl = app.querySelector('[data-az-item="' + key + '"]');
        const volEl = app.querySelector('[data-az-vol="' + key + '"]');
        patchAz[key] = {
          on: on && on.checked ? 1 : 0,
          time: normHmInput(timeEl && timeEl.value) || "06:30",
          item: Number(itemEl && itemEl.value) || 0,
          vol: Math.max(5, Math.min(100, Number(volEl && volEl.value) || 70)),
        };
      });
      try {
        const data = await api("/api/user/devices/" + encodeURIComponent(pid) + "/companion", {
          method: "PATCH",
          body: { companion: { azkar: patchAz } },
        });
        setBusy(btn, false);
        $("#az-status").textContent = data.sent_to_device ? "Saved. Device updates on next check-in." : "Saved.";
        toast("Azkar settings saved.", "ok");
      } catch (err) {
        setBusy(btn, false);
        toast(err.message, "error");
      }
    };
  }

  async function renderAzkarReader(params) {
    const session = (params && params.get("session")) || "morning";
    screenTitle.textContent = MAIN_TITLES["azkar-read"];
    app.innerHTML = `<div class="screen empty">Loading Azkar…</div>`;
    let data;
    try {
      data = await api("/api/user/azkar?session=" + encodeURIComponent(session));
    } catch (err) {
      app.innerHTML = `<div class="screen empty">${esc(err.message)}</div>`;
      return;
    }
    const items = data.items || [];
    const tabs = AZKAR_SESSIONS.map(([key, label]) =>
      `<a class="link" href="#/azkar-read?session=${encodeURIComponent(key)}" ${key === session ? 'style="font-weight:600"' : ""}>${esc(label)}</a>`).join(" · ");
    if (!items.length) {
      app.innerHTML = `<div class="screen"><p class="lead">${tabs}</p><p class="empty">No Azkar uploaded for this session yet.</p>
        <a class="link link-block" href="#/worship">Back</a></div>`;
      return;
    }
    app.innerHTML = `
      <div class="screen">
        <p class="lead">${tabs}</p>
        ${items.map((it) => `
          <article class="card" style="margin-top:12px">
            <h2 style="margin:0;font-size:1.05rem">${esc(it.title || "Azkar")}</h2>
            ${it.reciter ? `<p class="hint" style="margin-top:4px">${esc(it.reciter)}</p>` : ""}
            ${it.url
              ? `<audio controls preload="none" referrerpolicy="no-referrer" data-audio-src="${esc(it.url)}" style="width:100%;margin-top:8px"></audio>
                 <p class="hint err" data-audio-err hidden>Audio not working</p>`
              : `<p class="hint err">Audio not working</p>`}
          </article>`).join("")}
        <a class="link link-block" href="#/worship">Back to Worship</a>
      </div>`;
    bindSoloAudioPlayers(app);
  }

  function normHmInput(val) {
    const m = String(val || "").trim().match(/^(\d{1,2}):(\d{2})$/);
    if (!m) return "";
    const h = Math.max(0, Math.min(23, Number(m[1])));
    const mn = Math.max(0, Math.min(59, Number(m[2])));
    return String(h).padStart(2, "0") + ":" + String(mn).padStart(2, "0");
  }

  async function renderHadithSettings(params) {
    screenTitle.textContent = MAIN_TITLES.hadith;
    const pid = (params && params.get("pid")) || (state.devices[0] && state.devices[0].id) || "";
    if (!pid) {
      app.innerHTML = `<div class="screen empty">Pick a device first.</div>`;
      return;
    }
    app.innerHTML = `<div class="screen empty">Loading Hadith settings…</div>`;
    let companion;
    try {
      const data = await api("/api/user/devices/" + encodeURIComponent(pid) + "/companion");
      companion = data.companion || {};
    } catch (err) {
      app.innerHTML = `<div class="screen empty">${esc(err.message)}</div>`;
      return;
    }
    const hd = companion.hadith_daily || { count: 1, times: [] };
    const times = Array.isArray(hd.times) ? hd.times.slice(0, 5) : [];
    const timeRows = times.map((t, i) => `
      <div class="field row" data-hd-time="${i}">
        <input type="time" value="${esc(normHmInput(t) || "08:00")}">
        <button type="button" class="btn btn-sm btn-secondary" data-rm-time>Remove</button>
      </div>`).join("");
    app.innerHTML = `
      <div class="screen">
        <p class="lead">Device ${esc(pid)}. Daily Hadith is Pro — uses admin-published Hadith only.</p>
        <div class="field"><label>How many per day (0–5)</label>
          <input type="number" id="hd-count" min="0" max="5" value="${esc(String(hd.count ?? 1))}">
        </div>
        <div class="field"><label>Reminder times (HH:MM, up to 5)</label>
          <div id="hd-times">${timeRows}</div>
          <button type="button" class="btn btn-sm btn-secondary" id="hd-add-time">Add time</button>
        </div>
        <button type="button" class="btn btn-primary" id="hd-save">Save</button>
        <a class="link link-block" href="#/hadith-read?pid=${encodeURIComponent(pid)}">Read today</a>
        <a class="link link-block" href="#/hadith-read?pid=${encodeURIComponent(pid)}&section=favourites">Favourites</a>
        <a class="link link-block" href="#/hadith-read?pid=${encodeURIComponent(pid)}&section=history">History</a>
        <p class="lead" id="hd-status" style="font-size:0.85rem;margin-top:8px"></p>
        <a class="link link-block" href="#/worship">Back to Worship</a>
      </div>`;
    const timesWrap = $("#hd-times");
    $("#hd-add-time").onclick = () => {
      const n = timesWrap.querySelectorAll("[data-hd-time]").length;
      if (n >= 5) return;
      const div = document.createElement("div");
      div.className = "field row";
      div.dataset.hdTime = String(n);
      div.innerHTML = `<input type="time" value="12:00"><button type="button" class="btn btn-sm btn-secondary" data-rm-time>Remove</button>`;
      timesWrap.appendChild(div);
    };
    timesWrap.addEventListener("click", (e) => {
      if (e.target && e.target.matches("[data-rm-time]")) e.target.closest("[data-hd-time]").remove();
    });
    $("#hd-save").onclick = async () => {
      const btn = $("#hd-save");
      setBusy(btn, true, "Saving…");
      const cnt = Math.max(0, Math.min(5, Number($("#hd-count").value) || 0));
      const tlist = [];
      timesWrap.querySelectorAll("input[type=time]").forEach((inp) => {
        const nt = normHmInput(inp.value);
        if (nt && !tlist.includes(nt)) tlist.push(nt);
      });
      tlist.sort();
      try {
        const data = await api("/api/user/devices/" + encodeURIComponent(pid) + "/companion", {
          method: "PATCH",
          body: { companion: { hadith_daily: { count: cnt, times: tlist.slice(0, 5) } } },
        });
        setBusy(btn, false);
        $("#hd-status").textContent = data.sent_to_device ? "Saved. Device updates on next check-in." : "Saved.";
        toast("Hadith settings saved.", "ok");
      } catch (err) {
        setBusy(btn, false);
        toast(err.message, "error");
      }
    };
  }

  async function renderHadithReader(params) {
    const pid = (params && params.get("pid")) || (state.devices[0] && state.devices[0].id) || "";
    const section = (params && params.get("section")) || "today";
    screenTitle.textContent = MAIN_TITLES["hadith-read"];
    app.innerHTML = `<div class="screen empty">Loading…</div>`;
  const nav = `<p class="lead">
      <a class="link" href="#/hadith-read?pid=${encodeURIComponent(pid)}">Today</a> ·
      <a class="link" href="#/hadith-read?pid=${encodeURIComponent(pid)}&section=favourites">Favourites</a> ·
      <a class="link" href="#/hadith-read?pid=${encodeURIComponent(pid)}&section=history">History</a>
    </p>`;
    if (section === "favourites") {
      try {
        const fav = await api("/api/user/hadith/favourites");
        const nums = fav.numbers || [];
        if (!nums.length) {
          app.innerHTML = `<div class="screen">${nav}<p class="empty">No favourites yet.</p>
            <a class="link link-block" href="#/hadith?pid=${encodeURIComponent(pid)}">Settings</a></div>`;
          return;
        }
        const cards = await Promise.all(nums.map(async (n) => {
          try {
            const it = await api("/api/user/hadith/item/" + n);
            return { n, it };
          } catch (_) {
            return { n, it: null };
          }
        }));
        app.innerHTML = `<div class="screen">${nav}
          ${cards.map(({ n, it }) => it ? `
            <article class="card"><h2>#${esc(String(n))} ${esc(it.title || "")}</h2>
              <p>${esc(it.text || "")}</p>
              <p class="hint">${esc(it.source || "")}</p>
              <button type="button" class="btn btn-sm btn-secondary" data-unfav="${n}">Unfavourite</button>
            </article>` : `<article class="card"><p>Hadith #${esc(String(n))} — unavailable</p></article>`).join("")}
          <a class="link link-block" href="#/worship">Back</a></div>`;
        app.querySelectorAll("[data-unfav]").forEach((btn) => {
          btn.onclick = async () => {
            await api("/api/user/hadith/favourites", { method: "POST", body: { number: Number(btn.dataset.unfav) } });
            toast("Updated.", "ok");
            setRoute("hadith-read", new URLSearchParams({ pid, section: "favourites" }));
          };
        });
      } catch (err) {
        app.innerHTML = `<div class="screen empty">${esc(err.message)}</div>`;
      }
      return;
    }
    if (section === "history") {
      try {
        const hist = await api("/api/user/hadith/history");
        const rows = hist.history || [];
        app.innerHTML = `<div class="screen">${nav}
          ${rows.length ? rows.map((r) => `
            <p class="hint">${esc(r.created_at || "")} · #${esc(String(r.number))}${r.product_id ? " · " + esc(r.product_id) : ""}</p>`).join("")
            : `<p class="empty">No history yet.</p>`}
          <a class="link link-block" href="#/worship">Back</a></div>`;
      } catch (err) {
        app.innerHTML = `<div class="screen empty">${esc(err.message)}</div>`;
      }
      return;
    }
    try {
      const daily = await api("/api/user/hadith/daily?pid=" + encodeURIComponent(pid));
      if (daily.pro_required) {
        app.innerHTML = `<div class="screen">${nav}
          <p class="lead">Pro is required for Daily Hadith on this device.</p>
          <a class="link link-block" href="#/subscribe?pid=${encodeURIComponent(pid)}">Go Pro</a>
          <a class="link link-block" href="#/hadith?pid=${encodeURIComponent(pid)}">Settings</a></div>`;
        return;
      }
      const items = daily.items || [];
      if (!items.length) {
        app.innerHTML = `<div class="screen">${nav}
          <p class="empty">No Hadith scheduled today (count is 0 or nothing published yet).</p>
          <a class="link link-block" href="#/hadith?pid=${encodeURIComponent(pid)}">Settings</a></div>`;
        return;
      }
      const full = await Promise.all(items.map(async (row) => {
        const it = await api("/api/user/hadith/item/" + row.number);
        await api("/api/user/hadith/history", { method: "POST", body: { number: row.number, product_id: pid } });
        return { row, it };
      }));
      const favSet = new Set((await api("/api/user/hadith/favourites")).numbers || []);
      app.innerHTML = `<div class="screen">${nav}
        <p class="hint">${esc(daily.date || "")} · ${items.length} item(s)</p>
        ${full.map(({ row, it }) => `
          <article class="card">
            <h2>#${esc(String(row.number))} ${esc(it.title || row.title || "")}</h2>
            <p>${esc(it.text || "")}</p>
            <p class="hint">${esc(it.source || "")}</p>
            <button type="button" class="btn btn-sm btn-secondary" data-fav="${row.number}">
              ${favSet.has(row.number) ? "Unfavourite" : "Favourite"}
            </button>
          </article>`).join("")}
        <a class="link link-block" href="#/worship">Back</a></div>`;
      app.querySelectorAll("[data-fav]").forEach((btn) => {
        btn.onclick = async () => {
          await api("/api/user/hadith/favourites", { method: "POST", body: { number: Number(btn.dataset.fav) } });
          toast("Updated.", "ok");
          setRoute("hadith-read", new URLSearchParams({ pid }));
        };
      });
    } catch (err) {
      if (err.status === 402 || (err.message || "").toLowerCase().includes("pro")) {
        app.innerHTML = `<div class="screen">${nav}<p class="lead">Pro required.</p>
          <a class="link link-block" href="#/subscribe?pid=${encodeURIComponent(pid)}">Subscribe</a></div>`;
        return;
      }
      app.innerHTML = `<div class="screen empty">${esc(err.message)}</div>`;
    }
  }

  async function renderQuranHub() {
    screenTitle.textContent = MAIN_TITLES.quran;
    app.innerHTML = `
      <div class="screen">
        <p class="lead">Quran on your device plus tools on this phone.</p>
        <div class="hub-grid">
          <button type="button" class="hub-btn" data-go="quran-tools">Quran tools<span class="sub">Bookmarks, goal, sleep timer</span></button>
          <button type="button" class="hub-btn" data-go="daily-ayah">Daily Ayah<span class="sub">From Admin uploads</span></button>
          <button type="button" class="hub-btn" data-go="daily-dua">Daily Dua<span class="sub">From Admin uploads</span></button>
          <button type="button" class="hub-btn" data-go="names99">99 Names<span class="sub">From Admin uploads</span></button>
        </div>
      </div>`;
    app.querySelectorAll("[data-go]").forEach((btn) => {
      btn.onclick = () => setRoute(btn.dataset.go);
    });
  }

  async function renderDeviceHub() {
    screenTitle.textContent = MAIN_TITLES.device;
    try {
      if (!state.devices.length) await loadDevices();
    } catch (err) {
      app.innerHTML = `<div class="screen empty">${esc(err.message)}</div>`;
      return;
    }
    if (!state.devices.length) {
      app.innerHTML = `
        <div class="screen">
          <p class="lead">Claim your Quran Player with the 6-character code or QR.</p>
          <button type="button" class="btn btn-primary btn-lg" id="dh-add">Claim device</button>
        </div>`;
      $("#dh-add").onclick = () => setRoute("add");
      return;
    }
    app.innerHTML = `
      <div class="screen">
        <div class="hub-grid">
          <button type="button" class="hub-btn" data-go="add">Add another device</button>
          <button type="button" class="hub-btn" data-go="subscribe">Subscribe / Pro</button>
          <button type="button" class="hub-btn" data-go="device-settings">Device settings (UI menu)</button>
        </div>
        <div style="margin-top:14px">${state.devices.map(deviceCard).join("")}</div>
      </div>`;
    app.querySelectorAll("[data-go]").forEach((btn) => {
      btn.onclick = () => {
        const v = btn.dataset.go;
        if (v === "device-settings") {
          setRoute(v, new URLSearchParams({ pid: primaryPid() }));
        } else if (v === "subscribe") {
          setRoute(v, new URLSearchParams({ pid: primaryPid() }));
        } else setRoute(v);
      };
    });
    app.querySelectorAll(".card").forEach((card) => {
      const dpid = card.dataset.pid;
      card.querySelectorAll("[data-act]").forEach((btn) => {
        btn.addEventListener("click", () => deviceAction(dpid, btn.dataset.act, card));
      });
    });
  }

  async function renderTasbih() {
    screenTitle.textContent = MAIN_TITLES.tasbih;
    const key = "ruju_tasbih";
    const store = JSON.parse(localStorage.getItem(key) || '{"count":0,"target":33,"history":[]}');
    const history = Array.isArray(store.history) ? store.history : [];
    app.innerHTML = `
      <div class="screen">
        <div class="tasbih-display" id="tb-count">${esc(String(store.count || 0))}</div>
        <p class="lead" style="text-align:center;margin-top:0">Target: <strong id="tb-target">${esc(String(store.target || 33))}</strong></p>
        <div class="tasbih-tap" id="tb-tap" tabindex="0">Tap to count</div>
        <div class="btn-row">
          <button type="button" class="btn btn-secondary" data-preset="33">33</button>
          <button type="button" class="btn btn-secondary" data-preset="99">99</button>
          <button type="button" class="btn btn-secondary" data-preset="100">100</button>
        </div>
        <button type="button" class="btn btn-secondary" id="tb-reset">Reset</button>
        <button type="button" class="btn btn-primary" id="tb-save">Save to history</button>
        <div class="card" style="margin-top:16px">
          <h2>Recent (phone)</h2>
          ${history.length ? history.slice(0, 8).map((h) =>
            `<p class="meta">${esc(fmtDate(h.t))}: ${esc(String(h.count))} / ${esc(String(h.target))}</p>`).join("")
            : `<p class="meta">No history yet.</p>`}
        </div>
      </div>`;
    let count = Number(store.count) || 0;
    let target = Number(store.target) || 33;
    const persist = () => localStorage.setItem(key, JSON.stringify({ count, target, history }));
    const sync = () => {
      const el = $("#tb-count");
      if (el) el.textContent = String(count);
      const tg = $("#tb-target");
      if (tg) tg.textContent = String(target);
    };
    $("#tb-tap").addEventListener("click", () => {
      count += 1;
      if (count >= target) toast("Target reached.", "ok");
      sync();
      persist();
    });
    app.querySelectorAll("[data-preset]").forEach((btn) => {
      btn.onclick = () => { target = Number(btn.dataset.preset) || 33; sync(); persist(); };
    });
    $("#tb-reset").onclick = () => { count = 0; sync(); persist(); };
    $("#tb-save").onclick = async () => {
      const entry = { t: Date.now(), count, target };
      history.unshift(entry);
      store.history = history.slice(0, 50);
      persist();
      try {
        await api("/api/user/tasbih/history", { method: "POST", body: { count, target, label: "" } });
      } catch (_) { /* local only ok */ }
      toast("Saved.", "ok");
      renderTasbih();
    };
  }

  async function renderHijri() {
    screenTitle.textContent = MAIN_TITLES.hijri;
    const pid = primaryPid();
    let adj = 0;
    if (pid) {
      try {
        const data = await api("/api/user/devices/" + encodeURIComponent(pid) + "/companion");
        adj = (data.companion && data.companion.ui && data.companion.ui.hijri_adj) || 0;
      } catch (_) {}
    }
    const events = ISLAMIC_EVENTS.map((ev) =>
      `<div class="card"><h2>${esc(ev.name)}</h2><p class="meta">${esc(ev.note)}<br>Islamic month ${ev.month}, day ~${ev.day} (approximate)</p></div>`).join("");
    app.innerHTML = `
      <div class="screen">
        <div class="home-hero">
          <div class="label" style="font-size:0.75rem;color:var(--muted)">Today</div>
          <div class="next-prayer" style="font-size:1.4rem" id="hijri-display">${esc(hijriString(adj))}</div>
        </div>
        <div class="btn-row">
          <button type="button" class="btn btn-secondary" id="hij-minus">−1 day</button>
          <button type="button" class="btn btn-secondary" id="hij-plus">+1 day</button>
        </div>
        <button type="button" class="btn btn-primary" id="hij-save">Save adjust to device</button>
        <p class="lead" style="font-size:0.8rem">Adjust ±2 days to match local moon sighting (stored in companion ui.hijri_adj).</p>
        <h2 style="margin:18px 0 8px;font-size:1rem">Islamic events (approximate)</h2>
        ${events}
      </div>`;
    $("#hij-minus").onclick = () => { adj = Math.max(-2, adj - 1); $("#hijri-display").textContent = hijriString(adj); };
    $("#hij-plus").onclick = () => { adj = Math.min(2, adj + 1); $("#hijri-display").textContent = hijriString(adj); };
    $("#hij-save").onclick = async () => {
      if (!pid) { toast("Link a device to sync.", "error"); return; }
      const btn = $("#hij-save");
      setBusy(btn, true, "Saving…");
      try {
        await saveCompanionPatch(pid, { ui: { hijri_adj: adj } }, btn, "Saved. Sent to device on next check-in.");
      } catch (err) {
        setBusy(btn, false);
        toast(err.message, "error");
      }
    };
  }

  async function renderWorshipFeatures() {
    screenTitle.textContent = MAIN_TITLES["worship-features"];
    const pid = primaryPid();
    if (!pid) {
      app.innerHTML = `<div class="screen"><p class="lead">Link a device to sync these settings.</p>
        <button class="btn btn-primary" id="wf-add">Add device</button></div>`;
      $("#wf-add").onclick = () => setRoute("add");
      return;
    }
    app.innerHTML = `<div class="screen empty">Loading…</div>`;
    let companion;
    try {
      const data = await api("/api/user/devices/" + encodeURIComponent(pid) + "/companion");
      companion = data.companion || {};
    } catch (err) {
      app.innerHTML = `<div class="screen empty">${esc(err.message)}</div>`;
      return;
    }
    const f = companion.features || {};
    app.innerHTML = `
      <div class="screen">
        <div class="card">
          <h2>Friday</h2>
          <label class="field row"><input type="checkbox" id="ff-kahf" ${f.friday_kahf ? "checked" : ""}> Surah Al-Kahf reminder</label>
          <label class="field row"><input type="checkbox" id="ff-sal" ${f.friday_salawat ? "checked" : ""}> Extra Salawat on Friday</label>
        </div>
        <div class="card">
          <h2>Ramadan mode</h2>
          <label class="field row"><input type="checkbox" id="ff-ram" ${f.ramadan ? "checked" : ""}> Ramadan mode on</label>
          <label class="field">Suhoor offset (minutes before Fajr)
            <input type="number" id="ff-suhoor" min="-120" max="120" value="${esc(String(f.suhoor_offset != null ? f.suhoor_offset : -30))}">
          </label>
          <p class="meta">Iftar countdown follows Maghrib from your prayer times.</p>
        </div>
        <div class="card">
          <h2>Voluntary fasting reminders</h2>
          <label class="field row"><input type="checkbox" id="ff-mon" ${f.fast_mon ? "checked" : ""}> Mondays</label>
          <label class="field row"><input type="checkbox" id="ff-thu" ${f.fast_thu ? "checked" : ""}> Thursdays</label>
          <label class="field row"><input type="checkbox" id="ff-white" ${f.fast_white ? "checked" : ""}> White days (13–15)</label>
        </div>
        <div class="card">
          <h2>Device content menus</h2>
          <label class="field row"><input type="checkbox" id="ff-ayah" ${f.daily_ayah ? "checked" : ""}> Daily Ayah on device</label>
          <label class="field row"><input type="checkbox" id="ff-dua" ${f.daily_dua ? "checked" : ""}> Daily Dua on device</label>
          <label class="field row"><input type="checkbox" id="ff-names" ${f.names99 ? "checked" : ""}> 99 Names on device</label>
          <label class="field row"><input type="checkbox" id="ff-hijri" ${f.hijri !== 0 ? "checked" : ""}> Hijri on device status</label>
          <p class="meta">Content stays empty until Admin uploads authentic text.</p>
        </div>
        <button type="button" class="btn btn-primary" id="ff-save">Save</button>
      </div>`;
    $("#ff-save").onclick = async () => {
      const btn = $("#ff-save");
      setBusy(btn, true, "Saving…");
      const patch = {
        features: {
          friday_kahf: $("#ff-kahf").checked ? 1 : 0,
          friday_salawat: $("#ff-sal").checked ? 1 : 0,
          ramadan: $("#ff-ram").checked ? 1 : 0,
          suhoor_offset: Number($("#ff-suhoor").value) || 0,
          fast_mon: $("#ff-mon").checked ? 1 : 0,
          fast_thu: $("#ff-thu").checked ? 1 : 0,
          fast_white: $("#ff-white").checked ? 1 : 0,
          daily_ayah: $("#ff-ayah").checked ? 1 : 0,
          daily_dua: $("#ff-dua").checked ? 1 : 0,
          names99: $("#ff-names").checked ? 1 : 0,
          hijri: $("#ff-hijri").checked ? 1 : 0,
          tasbih: 1,
        },
      };
      try {
        await saveCompanionPatch(pid, patch, btn);
      } catch (err) {
        setBusy(btn, false);
        toast(err.message, "error");
      }
    };
  }

  async function renderDailyAyah() {
    screenTitle.textContent = MAIN_TITLES["daily-ayah"];
    app.innerHTML = `<div class="screen empty">Loading…</div>`;
    try {
      const data = await api("/api/user/daily-ayah");
      if (!data.configured || !data.item) {
        app.innerHTML = `<div class="screen"><div class="empty-state">No daily ayah yet.<br>Add content in Admin.</div></div>`;
        return;
      }
      const it = data.item;
      app.innerHTML = `<div class="screen"><article class="card">
        <p class="meta">Surah ${esc(String(it.surah))} : ${esc(String(it.ayah))}</p>
        <p style="font-size:1.1rem;line-height:1.6">${esc(it.arabic)}</p>
        <p class="meta">${esc(it.translit)}</p>
        <p>${esc(it.meaning)}</p>
        ${it.source ? `<p class="meta">Source: ${esc(it.source)}</p>` : ""}
      </article></div>`;
    } catch (err) {
      app.innerHTML = `<div class="screen empty">${esc(err.message)}</div>`;
    }
  }

  function bindSoloAudioPlayers(root) {
    const nodes = root.querySelectorAll("audio[data-audio-src], audio[src]");
    nodes.forEach((a) => {
      const src = a.getAttribute("data-audio-src") || a.getAttribute("src") || "";
      if (!a.getAttribute("src") && src) a.src = src;
      a.preload = "none";
      a.setAttribute("referrerpolicy", "no-referrer");
      let triedProxy = false;
      a.addEventListener("play", () => {
        root.querySelectorAll("audio").forEach((other) => {
          if (other !== a && !other.paused) other.pause();
        });
      });
      a.addEventListener("error", () => {
        if (!triedProxy && src && /^https?:\/\//i.test(src)) {
          triedProxy = true;
          a.src = API + "/api/media/proxy?url=" + encodeURIComponent(src);
          try { a.load(); } catch (_) {}
          return;
        }
        a.hidden = true;
        const err = a.parentElement && a.parentElement.querySelector("[data-audio-err]");
        if (err) err.hidden = false;
      });
    });
  }

  function bindAudioOnlyList(items, emptyMsg) {
    if (!items.length) {
      app.innerHTML = `<div class="screen"><div class="empty-state">${emptyMsg}</div></div>`;
      return;
    }
    app.innerHTML = `<div class="screen">
      ${items.map((it) => `
        <article class="card">
          <h2>${esc(it.title || "Track")}</h2>
          ${it.reciter ? `<p class="hint">${esc(it.reciter)}</p>` : ""}
          ${it.url
            ? `<audio controls preload="none" referrerpolicy="no-referrer" data-audio-src="${esc(it.url)}" style="width:100%;margin-top:8px"></audio>
               <p class="hint err" data-audio-err hidden>Audio not working</p>`
            : `<p class="hint err">Audio not working</p>`}
        </article>`).join("")}
    </div>`;
    bindSoloAudioPlayers(app);
  }

  async function renderSongsLibrary() {
    screenTitle.textContent = MAIN_TITLES.songs;
    app.innerHTML = `<div class="screen empty">Loading songs…</div>`;
    try {
      const idx = await fetch(CONTENT_BASE + "/songs/index.json", { cache: "no-store" }).then((r) => {
        if (!r.ok) throw new Error("Songs library not found");
        return r.json();
      });
      const pageSize = Number(idx.pageSize) || 10;
      const count = Number(idx.count) || 0;
      const pages = Math.max(1, Math.ceil(count / pageSize) || 1);
      const songs = [];
      for (let p = 1; p <= pages; p++) {
        const page = await fetch(
          CONTENT_BASE + "/songs/page" + String(p).padStart(3, "0") + ".json",
          { cache: "no-store" },
        ).then((r) => (r.ok ? r.json() : { songs: [] }));
        (page.songs || []).forEach((s) => {
          if (s && s.url) {
            songs.push({
              title: s.title || "Song",
              reciter: s.artist || "",
              url: s.url,
            });
          }
        });
      }
      bindAudioOnlyList(songs, "No songs uploaded.<br>Add content in Admin.");
    } catch (err) {
      app.innerHTML = `<div class="screen empty">${esc(err.message)}</div>`;
    }
  }

  async function renderDailyDua() {
    screenTitle.textContent = MAIN_TITLES["daily-dua"];
    app.innerHTML = `<div class="screen empty">Loading…</div>`;
    try {
      const data = await api("/api/user/dua");
      const items = (data.items || []).map((it) => ({
        title: it.title || "Dua",
        reciter: it.reciter || "",
        url: it.url || it.audio_url || "",
      }));
      bindAudioOnlyList(items, "No duas uploaded.<br>Add content in Admin.");
    } catch (err) {
      app.innerHTML = `<div class="screen empty">${esc(err.message)}</div>`;
    }
  }

  async function renderNames99() {
    screenTitle.textContent = MAIN_TITLES.names99;
    app.innerHTML = `<div class="screen empty">Loading…</div>`;
    try {
      const data = await api("/api/user/names99");
      const items = (data.items || []).map((it) => ({
        title: (it.number ? String(it.number) + ". " : "") + (it.title || it.translit || it.arabic || "Name"),
        reciter: it.reciter || "",
        url: it.url || it.audio_url || "",
      }));
      bindAudioOnlyList(items, "No names uploaded.<br>Add content in Admin.");
    } catch (err) {
      app.innerHTML = `<div class="screen empty">${esc(err.message)}</div>`;
    }
  }

  async function renderQuranTools() {
    screenTitle.textContent = MAIN_TITLES["quran-tools"];
    const pid = primaryPid();
    const localKey = "ruju_quran_local";
    const local = JSON.parse(localStorage.getItem(localKey) || "{}");
    let companion = { quran: {} };
    if (pid) {
      try {
        const data = await api("/api/user/devices/" + encodeURIComponent(pid) + "/companion");
        companion = data.companion || companion;
      } catch (_) {}
    }
    const q = companion.quran || {};
    const bookmarks = Array.isArray(local.bookmarks) ? local.bookmarks : [];
    app.innerHTML = `
      <div class="screen">
        <article class="card">
          <h2>Continue reading</h2>
          <p class="meta">${local.last ? esc(local.last) : "No saved position yet."}</p>
          <input class="field" id="qt-last" placeholder="e.g. Surah 2 : 255" value="${esc(local.last || "")}">
          <button type="button" class="btn btn-secondary" id="qt-last-save">Save on phone</button>
        </article>
        <article class="card">
          <h2>Bookmarks</h2>
          ${bookmarks.length ? bookmarks.map((b, i) => `<p class="meta">${esc(b)} <button type="button" class="btn btn-sm btn-secondary" data-rm-bm="${i}">Remove</button></p>`).join("") : `<p class="meta">None yet.</p>`}
          <input id="qt-bm" placeholder="Add bookmark label">
          <button type="button" class="btn btn-secondary" id="qt-bm-add">Add</button>
        </article>
        <article class="card">
          <h2>Synced to device</h2>
          <label class="field">Reading goal (ayahs)
            <input type="number" id="qt-goal" min="0" max="9999" value="${esc(String(q.goal_ayahs != null ? q.goal_ayahs : 0))}">
          </label>
          <label class="field">Sleep timer (minutes)
            <input type="number" id="qt-sleep" min="0" max="180" value="${esc(String(q.sleep_min != null ? q.sleep_min : 0))}">
          </label>
          <label class="field">Memo repeat
            <input type="number" id="qt-memo" min="1" max="99" value="${esc(String(q.memo_repeat != null ? q.memo_repeat : 1))}">
          </label>
          ${pid ? `<button type="button" class="btn btn-primary" id="qt-sync">Save &amp; send to device</button>` : `<p class="meta">Link a device to sync timer &amp; goal.</p>`}
        </article>
      </div>`;
    $("#qt-last-save").onclick = () => {
      local.last = ($("#qt-last").value || "").trim();
      localStorage.setItem(localKey, JSON.stringify(local));
      toast("Saved on phone.", "ok");
    };
    $("#qt-bm-add").onclick = () => {
      const v = ($("#qt-bm").value || "").trim();
      if (!v) return;
      bookmarks.push(v);
      local.bookmarks = bookmarks;
      localStorage.setItem(localKey, JSON.stringify(local));
      renderQuranTools();
    };
    app.querySelectorAll("[data-rm-bm]").forEach((btn) => {
      btn.onclick = () => {
        bookmarks.splice(Number(btn.dataset.rmBm), 1);
        local.bookmarks = bookmarks;
        localStorage.setItem(localKey, JSON.stringify(local));
        renderQuranTools();
      };
    });
    const syncBtn = $("#qt-sync");
    if (syncBtn) {
      syncBtn.onclick = async () => {
        setBusy(syncBtn, true, "Saving…");
        try {
          await saveCompanionPatch(pid, {
            quran: {
              goal_ayahs: Number($("#qt-goal").value) || 0,
              sleep_min: Number($("#qt-sleep").value) || 0,
              memo_repeat: Number($("#qt-memo").value) || 1,
            },
          }, syncBtn);
        } catch (err) {
          setBusy(syncBtn, false);
          toast(err.message, "error");
        }
      };
    }
  }

  async function renderQibla() {
    screenTitle.textContent = MAIN_TITLES.qibla;
    const u = state.user || {};
    let lat = u.lat != null ? Number(u.lat) : null;
    let lon = u.lon != null ? Number(u.lon) : null;
    if ((lat == null || lon == null) && navigator.geolocation) {
      app.innerHTML = `<div class="screen empty">Getting location…</div>`;
      await new Promise((resolve) => {
        navigator.geolocation.getCurrentPosition(
          (pos) => { lat = pos.coords.latitude; lon = pos.coords.longitude; resolve(); },
          () => resolve(),
          { timeout: 8000 },
        );
      });
    }
  const deg = (lat != null && lon != null) ? qiblaBearing(lat, lon) : null;
    app.innerHTML = `
      <div class="screen">
        ${deg != null ? `
          <div class="qibla-dial" id="qibla-dial">
            <span class="kaaba-mark" aria-hidden="true">🕋</span>
            <span class="needle" id="qibla-needle" style="transform:rotate(${esc(String(deg))}deg)"></span>
          </div>
          <p class="lead" style="text-align:center">${esc(deg.toFixed(1))}° from north to Kaaba</p>` : `
          <p class="lead">Set city in Account or allow location for Qibla bearing.</p>`}
        <p class="meta" style="font-size:0.8rem">Compass mode uses device orientation when supported; otherwise bearing only.</p>
      </div>`;
    let heading = 0;
    const onOrient = (e) => {
      const h = e.webkitCompassHeading != null ? e.webkitCompassHeading : (360 - (e.alpha || 0));
      heading = h;
      if (deg != null) {
        const needle = $("#qibla-needle");
        if (needle) needle.style.transform = "rotate(" + (deg - heading) + "deg)";
      }
    };
    if (window.DeviceOrientationEvent) {
      window.addEventListener("deviceorientationabsolute", onOrient);
      window.addEventListener("deviceorientation", onOrient);
    }
  }

  async function renderPrayerLog() {
    screenTitle.textContent = MAIN_TITLES["prayer-log"];
    const today = new Date().toISOString().slice(0, 10);
    const lsKey = "ruju_prayer_" + today;
    let prayers = JSON.parse(localStorage.getItem(lsKey) || "{}");
    try {
      const data = await api("/api/user/prayer-log?date=" + encodeURIComponent(today));
      if (data.prayers) prayers = data.prayers;
    } catch (_) {}
    const row = (name, label) => `
      <label><input type="checkbox" data-prayer="${name}" ${prayers[name] ? "checked" : ""}> ${label}</label>`;
    app.innerHTML = `
      <div class="screen">
        <p class="lead">Mark prayers for ${esc(today)}.</p>
        <div class="prayer-checks card">
          ${row("fajr", "Fajr")}${row("dhuhr", "Dhuhr")}${row("asr", "Asr")}
          ${row("maghrib", "Maghrib")}${row("isha", "Isha")}
        </div>
        <button type="button" class="btn btn-primary" id="pl-save">Save</button>
      </div>`;
    $("#pl-save").onclick = async () => {
      const next = {};
      app.querySelectorAll("[data-prayer]").forEach((cb) => {
        next[cb.dataset.prayer] = cb.checked;
      });
      localStorage.setItem(lsKey, JSON.stringify(next));
      try {
        await api("/api/user/prayer-log", { method: "PUT", body: { date: today, prayers: next } });
        toast("Saved.", "ok");
      } catch (_) {
        toast("Saved on phone.", "ok");
      }
    };
  }

  function renderZakat() {
    screenTitle.textContent = MAIN_TITLES.zakat;
    app.innerHTML = `
      <div class="screen">
        <p class="disclaimer">This tool only helps you estimate holdings. It is not a fatwa — confirm amounts and nisab with a qualified scholar.</p>
        <form id="zak-form">
          <label class="field">Gold value (your currency)
            <input type="number" name="gold" min="0" step="0.01" value="0"></label>
          <label class="field">Silver value
            <input type="number" name="silver" min="0" step="0.01" value="0"></label>
          <label class="field">Cash &amp; savings
            <input type="number" name="cash" min="0" step="0.01" value="0"></label>
          <label class="field">Other zakatable assets
            <input type="number" name="other" min="0" step="0.01" value="0"></label>
          <label class="field">Nisab reference (optional gold grams)
            <input type="number" name="nisab_g" min="0" step="0.1" value="85" title="Approximate; verify locally"></label>
          <button type="submit" class="btn btn-primary">Calculate (2.5%)</button>
        </form>
        <p id="zak-out" class="lead" style="margin-top:16px"></p>
      </div>`;
    $("#zak-form").onsubmit = (e) => {
      e.preventDefault();
      const fd = formData(e.target);
      const total = Number(fd.gold || 0) + Number(fd.silver || 0) + Number(fd.cash || 0) + Number(fd.other || 0);
      const zakat = total * 0.025;
      $("#zak-out").textContent = total > 0
        ? `Total zakatable: ${total.toFixed(2)} — indicative Zakat (2.5%): ${zakat.toFixed(2)}. Check nisab (~${fd.nisab_g}g gold) with a scholar before paying.`
        : "Enter your assets above.";
    };
  }

  function renderHelp() {
    screenTitle.textContent = MAIN_TITLES.help;
    app.innerHTML = `
      <div class="screen">
        <p class="lead">Pair a device by scanning its QR or entering the 6-character claim code. Never share the device token.</p>
        <div class="help-list">
          <a href="#/add">Add / claim a device</a>
          <a href="#/subscribe">Subscribe or renew Pro</a>
          <a href="./legal/privacy.html" target="_blank" rel="noopener">Privacy (draft)</a>
          <a href="./legal/terms.html" target="_blank" rel="noopener">Terms (draft)</a>
          <a href="./legal/refund.html" target="_blank" rel="noopener">Refunds (draft)</a>
        </div>
        <p class="lead" style="margin-top:16px">Pro: AI, Hadith and Q&amp;A. Free: Quran, Ustaz, Adhan, Salawat, Huruf, Songs.</p>
        <p class="lead" style="font-size:0.75rem;margin-top:12px">City coordinates: GeoNames (CC BY 4.0).</p>
      </div>`;
  }

  bottomNav.querySelectorAll("button").forEach((btn) => {
    btn.addEventListener("click", () => setRoute(btn.dataset.nav));
  });

  window.addEventListener("hashchange", () => render());

  if ("serviceWorker" in navigator) {
    window.addEventListener("load", () => {
      navigator.serviceWorker.register("./sw.js", { scope: "./" }).catch(() => {});
    });
  }

  (async function init() {
    quietWakeServer();
    loadPlans().catch(() => {});
    const cachedPro = loadCachedPro();
    if (cachedPro) {
      state.subStatus = {
        any_pro: cachedPro.any_pro,
        devices: cachedPro.devices || [],
        reminders: [],
        from_cache: true,
      };
    }
    const claim = claimFromStorage();
    const { view } = parseRoute();
    app.innerHTML = `<div class="screen empty">Opening Ruju…</div>`;
    const hasSession = await ensureOpenAccess();
    if (hasSession) {
      setNavVisible(true);
      syncPhoneTimeToDevices(); // fire-and-forget; bumps device config_version
      refreshSubscriptionStatus().catch(() => {});
      if (AUTH_VIEWS.has(view)) {
        redirectAwayFromAuth();
        return;
      }
      if (claim.code && (view === "devices" || view === "login" || view === "register" || !view)) {
        setRoute("add");
        return;
      }
    }
    render();
  })();
})();