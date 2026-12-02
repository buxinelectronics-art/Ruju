(() => {
  const API = (window.RUJU_API || "https://ruju-zxb0.onrender.com").replace(/\/$/, "");
  const $ = (id) => document.getElementById(id);
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const PLACEHOLDER = "./images/device-placeholder.svg";
  let product = null;
  let plans = null;
  let activeOrderRef = "";

  function workerBase() {
    return (
      (window.RUJU_WORKER || "").replace(/\/$/, "") ||
      (plans && plans.worker_base) ||
      (product && product.worker_base) ||
      "https://ruju.buxinelectronics.workers.dev"
    ).replace(/\/$/, "");
  }

  function ensureTestBanner(mode) {
    let el = document.getElementById("test-mode-banner");
    if (mode === "test" || mode === "testing") {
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

  function showWake(on, text, showRetry) {
    const ov = $("wake-overlay");
    if (!ov) return;
    ov.classList.toggle("hidden", !on);
    if (text) ov.querySelector(".wake-text").textContent = text;
    const retry = $("wake-retry");
    if (retry) retry.classList.toggle("hidden", !showRetry);
  }

  /** Quiet wake — never blocks page paint. */
  function quietWake() {
    try {
      fetch(API + "/api/health", { method: "GET", mode: "cors", cache: "no-store" }).catch(() => {});
    } catch (_) {}
  }

  async function withWakeRetry(fn, label) {
    const deadline = Date.now() + 180000;
    let attempt = 0;
    showWake(true, label || "Getting ready, this takes about a minute. Please wait.", false);
    while (Date.now() < deadline) {
      attempt += 1;
      try {
        const out = await fn();
        showWake(false);
        return out;
      } catch (err) {
        if (Date.now() >= deadline) break;
        await sleep(Math.min(4000, 1500 + attempt * 400));
      }
    }
    showWake(true, "Still getting ready. You can try again.", true);
    return new Promise((resolve, reject) => {
      const btn = $("wake-retry");
      if (!btn) return reject(new Error("Server not ready"));
      btn.onclick = async () => {
        try {
          resolve(await withWakeRetry(fn, label));
        } catch (e) {
          reject(e);
        }
      };
    });
  }

  function ytEmbed(url) {
    try {
      const u = new URL(url);
      if (u.hostname.includes("youtu.be")) return `https://www.youtube.com/embed/${u.pathname.slice(1)}`;
      if (u.hostname.includes("youtube.com")) {
        const id = u.searchParams.get("v");
        if (id) return `https://www.youtube.com/embed/${id}`;
        if (u.pathname.startsWith("/embed/")) return url;
      }
      if (u.hostname.includes("vimeo.com")) {
        const id = u.pathname.split("/").filter(Boolean).pop();
        if (id) return `https://player.vimeo.com/video/${id}`;
      }
    } catch (_) {}
    return "";
  }

  function isVideoFile(url) {
    return /\.(mp4|webm|ogg)(\?|$)/i.test(url || "");
  }

  function renderMedia(list) {
    const rail = $("media-rail");
    rail.replaceChildren();
    const items = Array.isArray(list) && list.length
      ? list
      : [{ type: "image", url: PLACEHOLDER, alt: "Ruju Quran Player" }];
    items.forEach((m, i) => {
      const type = (m.type || (isVideoFile(m.url) ? "video" : "image")).toLowerCase();
      const url = (m.url || "").trim();
      const wrap = document.createElement("div");
      wrap.className = "media-item";
      if (type === "video" && isVideoFile(url)) {
        const v = document.createElement("video");
        v.setAttribute("controls", "");
        v.setAttribute("playsinline", "");
        v.setAttribute("preload", "none");
        v.setAttribute("poster", PLACEHOLDER);
        if (i > 0) v.setAttribute("loading", "lazy");
        const src = document.createElement("source");
        src.src = url;
        src.type = "video/mp4";
        v.appendChild(src);
        v.addEventListener("error", () => {
          wrap.innerHTML = "";
          const img = document.createElement("img");
          img.src = PLACEHOLDER;
          img.alt = "Video unavailable";
          wrap.appendChild(img);
        });
        wrap.appendChild(v);
      } else if (type === "video" || type === "youtube" || type === "vimeo" || ytEmbed(url)) {
        const embed = ytEmbed(url);
        if (embed) {
          const iframe = document.createElement("iframe");
          iframe.src = embed;
          iframe.title = m.alt || "Product video";
          iframe.setAttribute("loading", "lazy");
          iframe.setAttribute("allowfullscreen", "");
          iframe.referrerPolicy = "strict-origin-when-cross-origin";
          wrap.appendChild(iframe);
        } else {
          const img = document.createElement("img");
          img.src = PLACEHOLDER;
          img.alt = "Video unavailable";
          wrap.appendChild(img);
        }
      } else {
        const img = document.createElement("img");
        img.src = url || PLACEHOLDER;
        img.alt = m.alt || "Product photo";
        img.loading = i === 0 ? "eager" : "lazy";
        img.decoding = "async";
        img.sizes = "(max-width: 560px) 100vw, 560px";
        img.onerror = () => { img.onerror = null; img.src = PLACEHOLDER; };
        wrap.appendChild(img);
      }
      rail.appendChild(wrap);
    });
  }

  function fill(data) {
    product = data;
    $("product-name").textContent = data.name || "Ruju Quran Player";
    $("product-desc").textContent = data.description || "";
    const gmd = data.price_gmd != null ? `GMD ${data.price_gmd}` : "";
    const usd = data.price_usd != null ? `USD ${data.price_usd}` : "";
    $("product-price").textContent = [gmd, usd].filter(Boolean).join(" · ") || "Coming soon";
    const ul = $("box-contents");
    ul.replaceChildren();
    (data.box_contents || []).forEach((item) => {
      const li = document.createElement("li");
      li.textContent = item;
      ul.appendChild(li);
    });
    renderMedia(data.media);
  }

  function newOrderRef() {
    const bytes = new Uint8Array(8);
    crypto.getRandomValues(bytes);
    return "shop_" + [...bytes].map((b) => b.toString(16).padStart(2, "0")).join("");
  }

  function deliveryMeta(orderId) {
    return {
      app: "ruju-shop",
      order_id: orderId,
      quantity: String(Number($("qty").value || 1)),
      customer_name: $("name").value.trim(),
      customer_phone: $("phone").value.trim(),
      customer_address: $("address").value.trim(),
      customer_email: ($("email").value || "").trim(),
    };
  }

  function validateDelivery() {
    if (!$("name").value.trim() || !$("phone").value.trim() || !$("address").value.trim()) {
      throw new Error("Please fill name, phone and address");
    }
  }

  function loadScript(src) {
    return new Promise((resolve, reject) => {
      if (document.querySelector(`script[src="${src}"]`)) return resolve();
      const s = document.createElement("script");
      s.src = src;
      s.onload = () => resolve();
      s.onerror = () => reject(new Error("Could not load payment buttons"));
      document.head.appendChild(s);
    });
  }

  async function setupPaypal() {
    const slot = $("paypal-button-container");
    slot.replaceChildren();
    const clientId = (plans && plans.paypal_client_id) || "";
    const enabled = plans && plans.paypal_enabled !== false;
    if (!enabled || !clientId || !product || !(Number(product.price_usd) > 0)) {
      return false;
    }
    await loadScript(`https://www.paypal.com/sdk/js?client-id=${encodeURIComponent(clientId)}&currency=USD`);
    window.paypal.Buttons({
      style: { layout: "vertical", shape: "rect", label: "pay" },
      createOrder: (_data, actions) => {
        validateDelivery();
        activeOrderRef = newOrderRef();
        const qty = Math.max(1, Number($("qty").value || 1));
        const unit = Number(product.price_usd);
        const total = (unit * qty).toFixed(2);
        const meta = deliveryMeta(activeOrderRef);
        try {
          localStorage.setItem("ruju_shop_order_" + activeOrderRef, JSON.stringify(meta));
        } catch (_) {}
        return actions.order.create({
          purchase_units: [{
            amount: { value: total, currency_code: "USD" },
            description: (product.name || "Ruju Quran Player") + " x" + qty,
            custom_id: "ruju-shop:" + activeOrderRef,
          }],
        });
      },
      onApprove: async (data, actions) => {
        try {
          await actions.order.capture();
        } catch (_) {}
        const ref = activeOrderRef || "";
        location.href = "./thanks.html?order=" + encodeURIComponent(ref) + "&pending=1";
      },
      onError: () => {
        $("msg").className = "msg err";
        $("msg").textContent = "PayPal could not start. Please try again.";
        $("msg").classList.remove("hidden");
      },
    }).render("#paypal-button-container");
    return true;
  }

  function payModem() {
    validateDelivery();
    const pk = (plans && plans.modem_public_key) || "";
    const base = (plans && plans.modem_checkout_base) || "https://test.checkout.modempay.com/api/pay";
    if (!(plans && plans.modem_enabled !== false) || !pk) {
      throw new Error("Modem Pay is not available yet. Please try again later.");
    }
    const qty = Math.max(1, Number($("qty").value || 1));
    const unit = Number(product.price_gmd || 0);
    if (!(unit > 0)) throw new Error("Price not ready");
    activeOrderRef = newOrderRef();
    const meta = deliveryMeta(activeOrderRef);
    try {
      localStorage.setItem("ruju_shop_order_" + activeOrderRef, JSON.stringify(meta));
    } catch (_) {}
    const returnUrl = new URL("./thanks.html", location.href);
    returnUrl.searchParams.set("order", activeOrderRef);
    returnUrl.searchParams.set("pending", "1");
    const cancelUrl = new URL("./", location.href);
    cancelUrl.searchParams.set("cancelled", "1");
    const form = document.createElement("form");
    form.method = "POST";
    form.action = base;
    const fields = {
      public_key: pk,
      amount: String(Math.round(unit * qty)),
      currency: "GMD",
      return_url: returnUrl.toString(),
      cancel_url: cancelUrl.toString(),
      customer_name: meta.customer_name,
      customer_email: meta.customer_email || "shop@ruju.app",
      customer_phone: meta.customer_phone,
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

  async function loadCatalogs() {
    const [prodRes, planRes] = await Promise.all([
      fetch("./product.json", { cache: "no-cache" }),
      fetch("../app/plans.json", { cache: "no-cache" }).catch(() => null),
    ]);
    if (!prodRes.ok) throw new Error("Could not load product");
    const prod = await prodRes.json();
    fill(prod);
    if (planRes && planRes.ok) {
      plans = await planRes.json();
      if (plans.worker_base) window.RUJU_WORKER = plans.worker_base;
      ensureTestBanner(plans.mode || "test");
    } else {
      ensureTestBanner((product && product.mode) || "test");
    }
    const paypalOk = await setupPaypal().catch(() => false);
    const modemOk = plans && plans.modem_enabled !== false && !!(plans.modem_public_key || "").trim();
    $("pay-modem").classList.toggle("hidden", !modemOk);
    const reasons = [];
    const mode = (plans && plans.mode) || "test";
    if (plans && plans.paypal_enabled !== false && !(plans.paypal_client_id || "").trim()) {
      reasons.push("PayPal Client ID (" + mode + ")");
    }
    if (plans && plans.modem_enabled !== false && !(plans.modem_public_key || "").trim()) {
      reasons.push("Modem public key (" + mode + ")");
    }
    if (!paypalOk && !modemOk) {
      $("pay-coming").style.display = "block";
      $("pay-coming").textContent =
        "Checkout is almost ready. Please check back shortly — product details above are correct.";
    } else {
      $("pay-coming").style.display = "none";
    }
    // Admin console: exact missing public fields (never secrets).
    if (reasons.length) console.info("[Ruju shop Admin] Missing in plans.json:", reasons.join("; "));
  }

  $("buy-now").addEventListener("click", () => {
    if (product && product.enabled === false) {
      $("msg").className = "msg";
      $("msg").textContent = "Coming soon";
      $("msg").classList.remove("hidden");
      return;
    }
    $("checkout").classList.remove("hidden");
    $("checkout").scrollIntoView({ behavior: "smooth", block: "start" });
  });
  $("close-checkout").addEventListener("click", () => $("checkout").classList.add("hidden"));
  $("pay-modem").addEventListener("click", () => {
    try {
      payModem();
    } catch (err) {
      $("msg").className = "msg err";
      $("msg").textContent = err.message || "Could not start payment";
      $("msg").classList.remove("hidden");
    }
  });

  if (new URLSearchParams(location.search).get("cancelled") === "1") {
    $("msg").className = "msg";
    $("msg").textContent = "Payment cancelled. You can try again when ready.";
    $("msg").classList.remove("hidden");
  }

  quietWake();
  loadCatalogs().catch(() => {
    fill({
      name: "Ruju Quran Player",
      description: "Product details will appear here when the catalog is available.",
      price_gmd: null,
      price_usd: null,
      box_contents: ["Quran Player device", "USB cable", "Quick start guide"],
      media: [{ type: "image", url: PLACEHOLDER, alt: "Placeholder" }],
    });
    $("msg").className = "msg";
    $("msg").textContent = "Coming soon — catalog is being updated.";
    $("msg").classList.remove("hidden");
  });

  // Expose for thanks page helpers
  window.__rujuShop = { workerBase, withWakeRetry, API };
})();
