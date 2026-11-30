(function () {
  "use strict";

  const $ = (sel, root = document) => root.querySelector(sel);
  const app = $("#app");
  const topBar = $("#top-bar");
  const bottomNav = $("#bottom-nav");
  const screenTitle = $("#screen-title");
  const toastEl = $("#toast");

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
  };
  const PRAYER_NAMES = ["fajr", "dhuhr", "asr", "maghrib", "isha"];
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
  const UI_MENU_META = [
    { id: "quran", label: "Quran" },
    { id: "ustaz", label: "Ustaz" },
    { id: "adhan", label: "Adhan" },
    { id: "huruf", label: "Huruf" },
    { id: "hadith", label: "Hadith (Pro)" },
    { id: "qa", label: "Q&A (Pro)" },
    { id: "songs", label: "Songs" },
    { id: "azkar", label: "Azkar" },
    { id: "tasbih", label: "Tasbih" },
    { id: "settings", label: "Settings" },
  ];
  const UI_MENU_DEFAULT = [
    "quran", "ustaz", "adhan", "huruf", "hadith", "qa", "songs", "azkar", "settings",
  ];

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
  const WAKE_MAX_MS = 180000; // silently wait for Render cold start
  const WAKE_GAP_MS = 2500;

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
    return /\/api\/user\/(login|register|google|forgot-password|reset-password|verify-email)(\?|$)/.test(path);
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
    while (Date.now() < deadline) {
      try {
        const res = await fetch(url, init);
        if (wake && isWakeStatus(res.status)) {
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
            throw new Error(err);
          }
          if (wake) {
            lastMsg = err;
            await sleep(WAKE_GAP_MS);
            continue;
          }
          throw new Error(err);
        }
        return data;
      } catch (e) {
        if (e && e.message && !/failed to fetch|network|load failed|abort/i.test(e.message)
            && e.name !== "TypeError") {
          throw e;
        }
        lastMsg = (e && e.message) || "Request failed";
        if (!wake) throw e;
        await sleep(WAKE_GAP_MS);
      }
    }
    throw new Error(lastMsg);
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
    ["token", "pid", "code", "claim", "claim_code", "c", "g", "s"].forEach((k) => {
      if (qs.get(k) && !params.get(k)) params.set(k, qs.get(k));
    });
    const code = params.get("c") || params.get("code") || params.get("claim") || params.get("claim_code")
      || sessionStorage.getItem("ruju_claim_code") || "";
    if (code) {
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
    bottomNav.querySelectorAll("button").forEach((btn) => {
      const on = btn.dataset.nav === view;
      btn.toggleAttribute("aria-current", on ? "page" : false);
    });
  }

  function formData(form) {
    const fd = new FormData(form);
    const o = {};
    fd.forEach((v, k) => {
      o[k] = v;
    });
    return o;
  }

  async function loadUser() {
    try {
      const data = await api("/api/user/me");
      if (!data || !data.user) {
        clearSession();
        return false;
      }
      state.user = data.user;
      saveSession(data.session_token || state.sessionToken, data.csrf || "");
      if (data.plans) state.plans = data.plans;
      if (data.providers) state.providers = data.providers;
      return true;
    } catch (_) {
      clearSession();
      return false;
    }
  }

  async function loadDevices() {
    const data = await api("/api/user/devices");
    state.devices = data.devices || [];
    if (!Array.isArray(state.devices)) state.devices = [];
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
    const open = new Set(["add", "help", "profile", "complete-profile"]);
    if (open.has(view)) return false;
    if (claimFromStorage().code) {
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
    const data = await api("/api/user/plans");
    state.plans = data.plans || data;
    state.providers = data.providers || state.providers;
  }

  async function loadPayments() {
    const data = await api("/api/user/payments");
    state.payments = data.payments || data || [];
    if (!Array.isArray(state.payments)) state.payments = [];
  }

  function claimFromStorage() {
    return {
      code: sessionStorage.getItem("ruju_claim_code") || "",
      product_id: sessionStorage.getItem("ruju_claim_product_id") || "",
    };
  }

  function clearClaimStorage() {
    sessionStorage.removeItem("ruju_claim_code");
    sessionStorage.removeItem("ruju_claim_product_id");
  }

  /* ---------- views ---------- */

  function renderLogin() {
    screenTitle.textContent = "Sign in";
    app.innerHTML = `
      <div class="screen">
        <p class="splash-logo">Ruju</p>
        <p class="lead">Sign in to manage your Quran Player devices.</p>
        <form id="login-form">
          <div class="field"><label>Email</label><input name="email" type="email" autocomplete="username" required></div>
          <div class="field"><label>Password</label><input name="password" type="password" autocomplete="current-password" required></div>
          <button type="submit" class="btn btn-primary">Sign in</button>
        </form>
        <a class="link link-block" href="#/forgot">Forgot password?</a>
        <div class="divider">or</div>
        <div id="google-btn-wrap"></div>
        <a class="link link-block" href="#/register">Create account</a>
      </div>`;
    $("#login-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const btn = e.target.querySelector('button[type="submit"]');
      setBusy(btn, true, "Signing in…");
      clearSession(); // drop stale token so login is a simple CORS request
      try {
        const body = formData(e.target);
        const data = await api("/api/user/login", { method: "POST", body, wake: true, auth: false });
        if (!data || !data.session_token) {
          throw new Error("Sign-in failed. Wait for the server update, then try again.");
        }
        saveSession(data.session_token, data.csrf);
        state.user = data.user;
        await bootAuthed();
        maybeGoClaim();
        setRoute(claimFromStorage().code ? "add" : "devices");
      } catch (err) {
        setBusy(btn, false);
        toast(err.message, "error");
      }
    });
    mountGoogle();
  }

  function renderRegister() {
    screenTitle.textContent = "Create account";
    app.innerHTML = `
      <div class="screen">
        <p class="lead">Register to claim and subscribe devices.</p>
        <form id="reg-form">
          <div class="field"><label>Name</label><input name="name" autocomplete="name" required></div>
          <div class="field"><label>Email</label><input name="email" type="email" autocomplete="username" required></div>
          ${cityFieldsHtml("reg")}
          <div class="field"><label>Password</label><input name="password" type="password" autocomplete="new-password" minlength="8" required></div>
          <button type="submit" class="btn btn-primary">Register</button>
        </form>
        <div class="divider">or</div>
        <div id="google-btn-wrap"></div>
        <a class="link link-block" href="#/login">Already have an account?</a>
        <p class="lead" style="margin-top:24px;font-size:0.8rem">
          By registering you agree to our
          <a class="link" href="./legal/terms.html" target="_blank" rel="noopener">Terms</a>,
          <a class="link" href="./legal/privacy.html" target="_blank" rel="noopener">Privacy</a>, and
          <a class="link" href="./legal/refund.html" target="_blank" rel="noopener">Refund</a> policies.
          City list: GeoNames CC BY 4.0.
        </p>
      </div>`;
    wireCitySearch("reg");
    $("#reg-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const btn = e.target.querySelector('button[type="submit"]');
      setBusy(btn, true, "Creating…");
      clearSession();
      try {
        const data = await api("/api/user/register", { method: "POST", body: formData(e.target), wake: true, auth: false });
        saveSession(data.session_token, data.csrf);
        state.user = data.user;
        toast("Account created. Check your email to verify.", "ok");
        maybeGoClaim();
        setRoute(claimFromStorage().code ? "add" : "devices");
      } catch (err) {
        setBusy(btn, false);
        toast(err.message, "error");
      }
    });
    mountGoogle();
  }

  function renderForgot() {
    screenTitle.textContent = "Forgot password";
    app.innerHTML = `
      <div class="screen">
        <p class="lead">We will email you a reset link.</p>
        <form id="forgot-form">
          <div class="field"><label>Email</label><input name="email" type="email" required></div>
          <button type="submit" class="btn btn-primary">Send reset link</button>
        </form>
        <a class="link link-block" href="#/login">Back to sign in</a>
      </div>`;
    $("#forgot-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await api("/api/user/forgot-password", { method: "POST", body: formData(e.target) });
        toast("If that email exists, a reset link was sent.", "ok");
        setRoute("login");
      } catch (err) {
        toast(err.message, "error");
      }
    });
  }

  function renderReset(token) {
    screenTitle.textContent = "New password";
    if (!token) {
      app.innerHTML = `<div class="screen empty">Invalid or missing reset link.</div>`;
      return;
    }
    app.innerHTML = `
      <div class="screen">
        <form id="reset-form">
          <div class="field"><label>New password</label><input name="password" type="password" minlength="8" required></div>
          <button type="submit" class="btn btn-primary">Update password</button>
        </form>
      </div>`;
    $("#reset-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const { password } = formData(e.target);
        await api("/api/user/reset-password", { method: "POST", body: { token, password } });
        toast("Password updated.", "ok");
        history.replaceState(null, "", location.pathname);
        setRoute("login");
      } catch (err) {
        toast(err.message, "error");
      }
    });
  }

  async function renderVerify(token) {
    screenTitle.textContent = "Verify email";
    app.innerHTML = `<div class="screen empty">Verifying…</div>`;
    if (!token) {
      app.innerHTML = `<div class="screen empty">Invalid verification link.</div>`;
      return;
    }
    try {
      await api("/api/user/verify-email", { method: "POST", body: { token } });
      app.innerHTML = `<div class="screen"><p class="lead">Email verified. You can sign in now.</p>
        <a class="btn btn-primary" href="#/login">Sign in</a></div>`;
    } catch (err) {
      app.innerHTML = `<div class="screen empty">${esc(err.message)}</div>`;
    }
  }

  function renderCompleteProfile() {
    screenTitle.textContent = "Complete profile";
    const u = state.user || {};
    app.innerHTML = `
      <div class="screen">
        <p class="lead">A few details to finish your account.</p>
        <form id="complete-form">
          <div class="field"><label>Name</label><input name="name" value="${esc(u.name || "")}" required></div>
          ${cityFieldsHtml("cp")}
          <button type="submit" class="btn btn-primary">Save</button>
        </form>
      </div>`;
    const country = $("#cp-country");
    const city = $("#cp-city");
    const addr = app.querySelector('textarea[name="address"]');
    if (country) country.value = u.country || "";
    if (city) city.value = u.city || "";
    if (addr) addr.value = u.address || "";
    if (u.lat != null) $("#cp-lat").value = u.lat;
    if (u.lon != null) $("#cp-lon").value = u.lon;
    if (u.timezone) $("#cp-tz").value = u.timezone;
    if (u.prayer_method) $("#cp-method").value = u.prayer_method;
    wireCitySearch("cp");
    $("#complete-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const data = await api("/api/user/me", { method: "PATCH", body: formData(e.target) });
        state.user = data.user || state.user;
        toast("Profile saved.", "ok");
        setRoute(claimFromStorage().code ? "add" : "devices");
      } catch (err) {
        toast(err.message, "error");
      }
    });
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
    app.innerHTML = `<div class="screen empty">Loading devices…</div>`;
    try {
      await loadDevices();
    } catch (err) {
      app.innerHTML = `<div class="screen empty">${esc(err.message)}</div>`;
      return;
    }
    if (!state.devices.length) {
      app.innerHTML = `
        <div class="screen">
          <h2 style="margin:0 0 8px">Connect your device</h2>
          <p class="lead">Scan the QR on the player or enter the 6-character claim code.</p>
          <button type="button" class="btn btn-primary" id="go-add">Enter claim code</button>
        </div>`;
      $("#go-add").addEventListener("click", () => setRoute("add"));
      return;
    }
    app.innerHTML = `<div class="screen">${state.devices.map(deviceCard).join("")}</div>`;
    app.querySelectorAll(".card").forEach((card) => {
      const pid = card.dataset.pid;
      card.querySelectorAll("[data-act]").forEach((btn) => {
        btn.addEventListener("click", () => deviceAction(pid, btn.dataset.act, card));
      });
    });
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
    app.innerHTML = `
      <div class="screen">
        <p class="lead">Enter the 6-character claim code shown on the device. Product ID is optional.</p>
        <form id="claim-form">
          <div class="field"><label>Claim code</label><input name="claim_code" required autocomplete="off" maxlength="8"
            value="${esc(claim.code)}" placeholder="e.g. AB12CD"></div>
          <div class="field"><label>Product ID (optional)</label><input name="product_id" autocomplete="off"
            value="${esc(claim.product_id)}" placeholder="QP-XXXXXXXX"></div>
          <button type="submit" class="btn btn-primary">Claim device</button>
        </form>
        <p class="scan-hint">Scanned a QR? The code is pre-filled when available.</p>
      </div>`;
    $("#claim-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const { claim_code, product_id } = formData(e.target);
      const body = { claim_code: claim_code.trim() };
      if (product_id && product_id.trim()) body.product_id = product_id.trim();
      try {
        const data = await api("/api/user/devices/claim", { method: "POST", body });
        clearClaimStorage();
        toast("Device linked.", "ok");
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

  async function renderSubscribe(params) {
    screenTitle.textContent = MAIN_TITLES.subscribe;
    const pid = params.get("pid") || state.subscribePid || "";
    app.innerHTML = `<div class="screen empty">Loading plans…</div>`;
    try {
      await loadPlans();
      if (!state.devices.length) await loadDevices();
    } catch (err) {
      app.innerHTML = `<div class="screen empty">${esc(err.message)}</div>`;
      return;
    }
    const plans = state.plans || {};
    const prov = state.providers || {};
    const modemOk = prov.modempay && prov.modempay.configured;
    const paypalOk = prov.paypal && prov.paypal.configured;
    if (!modemOk && state.selectedPlan.provider === "modempay" && paypalOk) {
      state.selectedPlan.provider = "paypal";
    }
    if (!paypalOk && state.selectedPlan.provider === "paypal" && modemOk) {
      state.selectedPlan.provider = "modempay";
    }
    const provider = state.selectedPlan.provider;
    const period = state.selectedPlan.period;
    const m = priceLabel(plans, prov, "monthly", provider);
    const y = priceLabel(plans, prov, "yearly", provider);
    const trial = plans.trial_days ? `${plans.trial_days}-day trial once per device` : "No free trial";
    const mode = (prov.mode || "test").toUpperCase();
    const devOpts = state.devices
      .map((d) => {
        const id = d.id;
        return `<option value="${esc(id)}" ${id === pid ? "selected" : ""}>${esc(d.name || id)}</option>`;
      })
      .join("");
    const providerOpts = [
      modemOk ? `<option value="modempay" ${provider === "modempay" ? "selected" : ""}>Modem Pay (GMD)</option>` : "",
      paypalOk ? `<option value="paypal" ${provider === "paypal" ? "selected" : ""}>PayPal (USD, auto-renew)</option>` : "",
    ].join("");
    app.innerHTML = `
      <div class="screen">
        <p class="lead">Pro unlocks AI, Hadith and Q&amp;A on one device. Mode: ${esc(mode)}. ${esc(trial)}.</p>
        ${!modemOk && !paypalOk ? `<p class="lead" style="color:#a00">Payments are not configured yet.</p>` : ""}
        <form id="sub-form">
          <div class="field"><label>Device</label>
            <select name="pid" required>${devOpts || '<option value="">No devices</option>'}</select>
          </div>
          <div class="plan-grid">
            <div class="plan-card ${period === "monthly" ? "selected" : ""}" data-period="monthly">
              <div class="price">${esc(m)}</div>
              <div class="period">Monthly</div>
            </div>
            <div class="plan-card ${period === "yearly" ? "selected" : ""}" data-period="yearly">
              <div class="price">${esc(y)}</div>
              <div class="period">Yearly</div>
            </div>
          </div>
          <div class="field" style="margin-top:16px"><label>Payment provider</label>
            <select name="provider">${providerOpts || '<option value="">Unavailable</option>'}</select>
          </div>
          <button type="submit" class="btn btn-primary" ${!devOpts || !providerOpts ? "disabled" : ""}>Continue to pay</button>
        </form>
        <p class="lead" style="font-size:0.8rem;margin-top:16px">Success pages do not unlock Pro — only a verified payment does.
          <a class="link" href="./legal/refund.html" target="_blank" rel="noopener">Refund policy</a>.</p>
      </div>`;
    app.querySelectorAll(".plan-card").forEach((el) => {
      el.addEventListener("click", () => {
        state.selectedPlan.period = el.dataset.period;
        renderSubscribe(params);
      });
    });
    const sel = app.querySelector('select[name="provider"]');
    if (sel) sel.addEventListener("change", () => {
      state.selectedPlan.provider = sel.value;
      renderSubscribe(params);
    });
    $("#sub-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = formData(e.target);
      try {
        const res = await api("/api/user/devices/" + encodeURIComponent(fd.pid) + "/subscribe", {
          method: "POST",
          body: { provider: fd.provider, period: state.selectedPlan.period },
        });
        if (res.checkout_url) {
          location.href = res.checkout_url;
          return;
        }
        toast("Checkout started.", "ok");
        setRoute("devices");
      } catch (err) {
        toast(err.message, "error");
      }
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
        <form id="prof-form">
          <div class="field"><label>Name</label><input name="name" value="${esc(u.name || "")}"></div>
          <div class="field"><label>Email</label><input value="${esc(u.email || "")}" disabled></div>
          <div class="field"><label>Country</label><input name="country" value="${esc(u.country || "")}"></div>
          <div class="field"><label>Address</label><textarea name="address" rows="2">${esc(u.address || "")}</textarea></div>
          <button type="submit" class="btn btn-primary">Save changes</button>
        </form>
        <div class="profile-section">
          <h3>Help &amp; legal</h3>
          <div class="help-list">
            <a href="mailto:support@ruju.app">Contact support</a>
            <a href="./legal/privacy.html" target="_blank" rel="noopener">Privacy policy</a>
            <a href="./legal/terms.html" target="_blank" rel="noopener">Terms of service</a>
            <a href="./legal/refund.html" target="_blank" rel="noopener">Refund policy</a>
          </div>
        </div>
        <button type="button" class="btn btn-danger" id="logout-btn" style="margin-top:24px">Sign out</button>
        <button type="button" class="btn btn-secondary" id="delete-btn" style="margin-top:12px">Delete account</button>
      </div>`;
    $("#prof-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const data = await api("/api/user/me", { method: "PATCH", body: formData(e.target) });
        state.user = data.user || state.user;
        toast("Profile updated.", "ok");
      } catch (err) {
        toast(err.message, "error");
      }
    });
    $("#logout-btn").addEventListener("click", async () => {
      try {
        await api("/api/user/logout", { method: "POST" });
      } catch (_) { /* noop */ }
      clearSession();
      state.devices = [];
      setNavVisible(false);
      setRoute("login");
    });
    $("#delete-btn").addEventListener("click", async () => {
      if (!confirm("Permanently delete your account? Cancel renewals on all devices first.")) return;
      try {
        await api("/api/user/me", { method: "DELETE" });
        clearSession();
        setNavVisible(false);
        setRoute("login");
        toast("Account deleted.", "ok");
      } catch (err) {
        toast(err.message, "error");
      }
    });
  }

  /* ---------- Google ---------- */

  let gsiLoaded = false;

  function mountGoogle() {
    const cid = window.RUJU_GOOGLE_CLIENT_ID;
    const wrap = $("#google-btn-wrap");
    if (!wrap || !cid) {
      if (wrap) wrap.innerHTML = "";
      return;
    }
  const renderBtn = () => {
      if (!window.google || !google.accounts) return;
      google.accounts.id.initialize({
        client_id: cid,
        callback: onGoogleCredential,
      });
      google.accounts.id.renderButton(wrap, {
        theme: "filled_black",
        size: "large",
        width: Math.min(320, window.innerWidth - 48),
      });
    };
    if (gsiLoaded && window.google) {
      renderBtn();
      return;
    }
    const s = document.createElement("script");
    s.src = "https://accounts.google.com/gsi/client";
    s.async = true;
    s.onload = () => {
      gsiLoaded = true;
      renderBtn();
    };
    document.head.appendChild(s);
  }

  async function onGoogleCredential(res) {
    const wrap = $("#google-btn-wrap");
    if (wrap) wrap.innerHTML = `<p class="lead">Signing in…</p>`;
    clearSession();
    try {
      const data = await api("/api/user/google", {
        method: "POST",
        body: { credential: res.credential },
        wake: true,
        auth: false,
      });
      saveSession(data.session_token, data.csrf);
      state.user = data.user || null;
      await bootAuthed();
      if ((data.user && data.user.need_profile) || !(state.user && state.user.country && state.user.address)) {
        setRoute("complete-profile");
      } else {
        maybeGoClaim();
        setRoute(claimFromStorage().code ? "add" : "devices");
      }
    } catch (err) {
      toast(err.message, "error");
      mountGoogle();
    }
  }

  /* ---------- boot & router ---------- */

  function maybeGoClaim() {
    const c = claimFromStorage();
    if (c.code) setRoute("add");
  }

  async function bootAuthed() {
    await loadUser();
    if (state.user && state.user.needs_profile) {
      setRoute("complete-profile");
    }
  }

  async function render() {
    const { view, params } = parseRoute();
    if (!state.user && !AUTH_VIEWS.has(view)) {
      setNavVisible(false);
      const ok = await loadUser();
      if (!ok) {
        setRoute(claimFromStorage().code ? "register" : "login");
        return;
      }
    }
    if (state.user && (state.user.needs_profile || state.user.need_profile)
        && view !== "complete-profile" && view !== "verify" && view !== "reset") {
      setNavVisible(false);
      renderCompleteProfile();
      return;
    }
    if (state.user && AUTH_VIEWS.has(view) && view !== "complete-profile" && view !== "verify" && view !== "reset") {
      setNavVisible(true);
      syncNav("devices");
      setRoute(claimFromStorage().code ? "add" : "devices");
      return;
    }
    const authed = Boolean(state.user);
    setNavVisible(authed && !AUTH_VIEWS.has(view));
    if (authed && !AUTH_VIEWS.has(view)) syncNav(view);

    if (authed && !AUTH_VIEWS.has(view) && view !== "add" && view !== "help" && view !== "profile") {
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
      case "login": renderLogin(); break;
      case "register": renderRegister(); break;
      case "forgot": renderForgot(); break;
      case "reset": renderReset(params.get("token")); break;
      case "verify": await renderVerify(params.get("token")); break;
      case "complete-profile": renderCompleteProfile(); break;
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
    if (!state.devices.length) {
      app.innerHTML = `<div class="screen"><p class="lead">Connect a device to manage Adhan and reminders.</p>
        <button type="button" class="btn btn-primary" id="w-add">Add device</button></div>`;
      $("#w-add").onclick = () => setRoute("add");
      return;
    }
    app.innerHTML = `
      <div class="screen">
        <p class="lead">Worship settings are saved per device and sent when it checks in.</p>
        ${state.devices.map((d) => `
          <article class="card">
            <h2>${esc(d.name || d.id)}</h2>
            <div class="btn-row">
              <button type="button" class="btn btn-primary" data-adhan="${esc(d.id)}">Adhan</button>
              <button type="button" class="btn btn-secondary" data-salawat="${esc(d.id)}">Salawat</button>
              <button type="button" class="btn btn-secondary" data-azkar="${esc(d.id)}">Azkar</button>
              <button type="button" class="btn btn-secondary" data-hadith="${esc(d.id)}">Hadith</button>
              <button type="button" class="btn btn-secondary" data-device="${esc(d.id)}">Device settings</button>
            </div>
          </article>`).join("")}
        <p class="lead" style="font-size:0.8rem;margin-top:16px">Salawat reminders are free. The device plays automatically when a voice is uploaded in Admin.</p>
      </div>`;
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
    let menu = Array.isArray(ui.menu) && ui.menu.length ? ui.menu.slice() : UI_MENU_DEFAULT.slice();
    const hidden = new Set(Array.isArray(ui.hidden) ? ui.hidden.map((x) => String(x).toLowerCase()) : []);
    const start = String(ui.start || "home").toLowerCase();
    const brightness = ui.brightness != null ? Number(ui.brightness) : 100;
    const volume = ui.volume != null ? Number(ui.volume) : -1;
    const time24 = ui.time24 != null ? Number(ui.time24) : 1;
    const lang = String(ui.lang || "en");

    function menuRowsHtml() {
      return menu.map((id, idx) => {
        const meta = UI_MENU_META.find((m) => m.id === id) || { id, label: id };
        const vis = !hidden.has(id);
        return `
          <div class="card" data-menu-id="${esc(id)}" style="margin-bottom:8px">
            <label class="field row">
              <input type="checkbox" class="menu-vis" data-id="${esc(id)}" ${vis ? "checked" : ""}>
              ${esc(meta.label)}
            </label>
            <div class="btn-row">
              <button type="button" class="btn btn-sm btn-secondary menu-up" data-idx="${idx}" ${idx === 0 ? "disabled" : ""}>Up</button>
              <button type="button" class="btn btn-sm btn-secondary menu-down" data-idx="${idx}"
                ${idx >= menu.length - 1 ? "disabled" : ""}>Down</button>
            </div>
          </div>`;
      }).join("");
    }

    function paint() {
      const wrap = $("#dev-menu-list");
      if (wrap) wrap.innerHTML = menuRowsHtml();
      wrap.querySelectorAll(".menu-vis").forEach((cb) => {
        cb.onchange = () => {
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

    app.innerHTML = `
      <div class="screen">
        <p class="lead">Personalise this device. Settings sync on the next check-in.</p>
        <div class="field"><label>Start screen</label>
          <select id="ui-start">${startOpts}</select></div>
        <h3 style="margin:16px 0 8px;font-size:1rem">Home menu</h3>
        <div id="dev-menu-list">${menuRowsHtml()}</div>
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
        <button type="button" class="btn btn-primary" id="ui-save">Save</button>
        <button type="button" class="btn btn-secondary" id="ui-copy" style="margin-top:8px">Copy to my other devices</button>
        <p id="ui-status" class="lead" style="font-size:0.8rem;margin-top:12px"></p>
        <a class="link link-block" href="#/devices">Back to Home</a>
      </div>`;

    paint();
    $("#ui-bright").oninput = (e) => { $("#ui-bright-lbl").textContent = e.target.value + "%"; };
    $("#ui-vol").oninput = (e) => {
      const v = Number(e.target.value);
      $("#ui-vol-lbl").textContent = v < 0 ? "Use device" : v + "%";
    };

    $("#ui-save").onclick = async () => {
      const patch = {
        ui: {
          start: $("#ui-start").value,
          menu: menu.slice(),
          hidden: [...hidden],
          brightness: Number($("#ui-bright").value),
          volume: Number($("#ui-vol").value),
          time24: $("#ui-time24").checked ? 1 : 0,
          lang: ( $("#ui-lang").value || "en").trim().slice(0, 8) || "en",
        },
      };
      $("#ui-status").textContent = "Saving…";
      try {
        const data = await api("/api/user/devices/" + encodeURIComponent(pid) + "/companion", {
          method: "PATCH",
          body: { companion: patch },
        });
        const ver = (data.companion && data.companion.companion_version) || "";
        $("#ui-status").textContent = data.sent_to_device
          ? "Saved. Sent to device on next check-in" + (ver ? " (companion v" + ver + ")." : ".")
          : "Saved.";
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
    let voices = [];
    let defaultVoice = "";
    try {
      const [cData, vData] = await Promise.all([
        api("/api/user/devices/" + encodeURIComponent(pid) + "/companion"),
        api("/api/user/salawat/voices"),
      ]);
      companion = cData.companion || {};
      voices = vData.voices || [];
      defaultVoice = vData.default || "";
    } catch (err) {
      app.innerHTML = `<div class="screen empty">${esc(err.message)}</div>`;
      return;
    }
    const sw = companion.salawat || { on: 1, every: 10, voice: "default", vol: 70, quiet: [22, 6], days: [1, 1, 1, 1, 1, 1, 1] };
    const every = Number(sw.every) || 10;
    const preset = SALAWAT_EVERY.includes(every) ? String(every) : "custom";
    const quiet = sw.quiet || [22, 6];
    const days = Array.isArray(sw.days) && sw.days.length >= 7 ? sw.days : [1, 1, 1, 1, 1, 1, 1];
    const voiceOpts = voices.length
      ? voices.map((v) => `<option value="${esc(v.id)}" ${(sw.voice === v.id || (!sw.voice && v.default)) ? "selected" : ""}>${esc(v.id)}${v.default ? " (default)" : ""}</option>`).join("")
      : `<option value="default">Default (upload in Admin)</option>`;
    const dayBoxes = SALAWAT_DAYS.map((label, i) =>
      `<label class="field row"><input type="checkbox" name="day" data-day="${i}" ${days[i] ? "checked" : ""}> ${label}</label>`).join("");
    app.innerHTML = `
      <div class="screen">
        <p class="lead">Device ${esc(pid)}. Salawat is a free reminder — short clip on a schedule.</p>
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
        <div class="field"><label>Voice</label>
          <select id="sw-voice">${voiceOpts}</select>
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
        everyMin = Number($("#sw-every-custom").value) || 10;
      }
      everyMin = Math.max(1, Math.min(180, everyMin));
      const dayArr = [];
      app.querySelectorAll("[data-day]").forEach((cb) => {
        dayArr.push(cb.checked ? 1 : 0);
      });
      const voiceVal = $("#sw-voice").value || "default";
      const patch = {
        salawat: {
          on: $("#sw-on").checked ? 1 : 0,
          every: everyMin,
          voice: voiceVal,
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
    ["after_prayer", "After each prayer"],
    ["waking", "Waking up"],
  ];

  async function renderAzkarSettings(params) {
    screenTitle.textContent = MAIN_TITLES.azkar;
    const pid = (params && params.get("pid")) || (state.devices[0] && state.devices[0].id) || "";
    if (!pid) {
      app.innerHTML = `<div class="screen empty">Pick a device first.</div>`;
      return;
    }
    app.innerHTML = `<div class="screen empty">Loading Azkar settings…</div>`;
    let companion;
    try {
      const data = await api("/api/user/devices/" + encodeURIComponent(pid) + "/companion");
      companion = data.companion || {};
    } catch (err) {
      app.innerHTML = `<div class="screen empty">${esc(err.message)}</div>`;
      return;
    }
    const az = companion.azkar || {
      morning: 1, afternoon: 1, night: 1, after_prayer: 0, waking: 0, speak: 1, count: 5, trigger: "after_prayer",
    };
    const sessBoxes = AZKAR_SESSIONS.map(([key, label]) =>
      `<label class="field row"><input type="checkbox" data-az-session="${key}" ${az[key] ? "checked" : ""}> ${label}</label>`).join("");
    app.innerHTML = `
      <div class="screen">
        <p class="lead">Device ${esc(pid)}. Azkar is free on the player. Content comes from Admin uploads only.</p>
        <div class="field"><label>Sessions</label>${sessBoxes}</div>
        <div class="field"><label>How many items per reminder</label>
          <input type="number" id="az-count" min="1" max="32" value="${esc(String(az.count || 5))}">
        </div>
        <label class="field row"><input type="radio" name="az-trigger" value="after_prayer" ${az.trigger !== "time" ? "checked" : ""}> Remind after prayer time</label>
        <label class="field row"><input type="radio" name="az-trigger" value="time" ${az.trigger === "time" ? "checked" : ""}> Fixed schedule (with prayer windows)</label>
        <label class="field row"><input type="checkbox" id="az-speak" ${az.speak ? "checked" : ""}> Speak first item (when audio uploaded)</label>
        <label class="field row"><input type="checkbox" id="az-showonly" ${az.speak === 0 ? "checked" : ""}> Show only (no auto audio)</label>
        <button type="button" class="btn btn-primary" id="az-save">Save</button>
        <a class="link link-block" href="#/azkar-read?session=morning">Read today's Azkar</a>
        <p class="lead" id="az-status" style="font-size:0.85rem;margin-top:8px"></p>
        <a class="link link-block" href="#/worship">Back to Worship</a>
      </div>`;
    const showOnly = $("#az-showonly");
    const speak = $("#az-speak");
    showOnly.onchange = () => { if (showOnly.checked) speak.checked = false; };
    speak.onchange = () => { if (speak.checked) showOnly.checked = false; };
    $("#az-save").onclick = async () => {
      const btn = $("#az-save");
      setBusy(btn, true, "Saving…");
      const patchAz = { count: Number($("#az-count").value) || 5, trigger: "after_prayer", speak: 1 };
      AZKAR_SESSIONS.forEach(([key]) => {
        const cb = app.querySelector('[data-az-session="' + key + '"]');
        patchAz[key] = cb && cb.checked ? 1 : 0;
      });
      const trig = app.querySelector('input[name="az-trigger"]:checked');
      if (trig) patchAz.trigger = trig.value;
      patchAz.speak = showOnly.checked ? 0 : (speak.checked ? 1 : 0);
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
            <p class="arabic-block" dir="rtl" style="font-size:1.2rem;line-height:1.5">${esc(it.arabic || "")}</p>
            <p style="margin-top:8px"><em>${esc(it.translit || "")}</em></p>
            <p>${esc(it.meaning || "")}</p>
            <p class="hint">Repeat × ${esc(String(it.repeat || 1))}${it.source ? " · " + esc(it.source) : ""}</p>
          </article>`).join("")}
        <a class="link link-block" href="#/worship">Back to Worship</a>
      </div>`;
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
    const claim = claimFromStorage();
    const { view } = parseRoute();
    const hasSession = await loadUser();
    if (hasSession) {
      setNavVisible(true);
      if (claim.code && view === "devices") {
        setRoute("add");
        return;
      }
    }
    render();
  })();
})();