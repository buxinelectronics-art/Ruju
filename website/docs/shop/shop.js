(() => {
  const API = window.RUJU_API || "https://ruju-zxb0.onrender.com";
  const $ = (id) => document.getElementById(id);
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  async function fetchCatalog(retries = 8) {
    $("waiting").classList.remove("hidden");
    $("waiting").textContent = "Please wait a moment, getting ready…";
    for (let i = 0; i < retries; i++) {
      try {
        const r = await fetch(API + "/api/shop/catalog", { headers: { Accept: "application/json" } });
        if (r.status === 503) {
          await sleep(2500);
          continue;
        }
        const data = await r.json();
        if (!r.ok) throw new Error(data.error || "Could not load shop");
        $("waiting").classList.add("hidden");
        return data;
      } catch (err) {
        if (i === retries - 1) {
          $("waiting").textContent = "Still waking up. Pull to refresh in a moment.";
          throw err;
        }
        await sleep(2500);
      }
    }
    throw new Error("Shop unavailable");
  }

  function fill(data) {
    $("product-name").textContent = data.name || "Ruju Quran Player";
    $("product-desc").textContent = data.description || "";
    const gmd = data.price_gmd != null ? `GMD ${data.price_gmd}` : "";
    const usd = data.price_usd != null ? `USD ${data.price_usd}` : "";
    $("product-price").textContent = [gmd, usd].filter(Boolean).join(" · ");
    const ul = $("box-contents");
    ul.replaceChildren();
    (data.box_contents || []).forEach((item) => {
      const li = document.createElement("li");
      li.textContent = item;
      ul.appendChild(li);
    });
    const modem = data.providers && data.providers.modempay && data.providers.modempay.enabled;
    const paypal = data.providers && data.providers.paypal && data.providers.paypal.enabled;
    $("pay-modem").classList.toggle("hidden", !modem);
    $("pay-paypal").classList.toggle("hidden", !paypal);
    window.__shop = data;
  }

  async function checkout(provider) {
    const msg = $("msg");
    msg.className = "msg";
    msg.textContent = "Preparing secure checkout…";
    msg.classList.remove("hidden");
    const body = {
      provider,
      name: $("name").value.trim(),
      phone: $("phone").value.trim(),
      address: $("address").value.trim(),
      quantity: Number($("qty").value || 1),
      email: ($("email") && $("email").value.trim()) || "",
    };
    for (let i = 0; i < 6; i++) {
      try {
        const r = await fetch(API + "/api/shop/checkout", {
          method: "POST",
          headers: { "Content-Type": "application/json", Accept: "application/json" },
          body: JSON.stringify(body),
        });
        const data = await r.json().catch(() => ({}));
        if (r.status === 503) {
          msg.textContent = "Please wait a moment, getting ready…";
          await sleep(2500);
          continue;
        }
        if (!r.ok) throw new Error(data.error || "Could not start payment");
        if (data.checkout_url) {
          location.href = data.checkout_url;
          return;
        }
        throw new Error("No checkout link");
      } catch (err) {
        if (i === 5) {
          msg.className = "msg err";
          msg.textContent = err.message || "Something went wrong. Please try again.";
          return;
        }
        await sleep(2000);
      }
    }
  }

  $("buy-now").addEventListener("click", () => {
    $("checkout").classList.remove("hidden");
    $("checkout").scrollIntoView({ behavior: "smooth", block: "start" });
  });
  $("pay-modem").addEventListener("click", () => checkout("modempay"));
  $("pay-paypal").addEventListener("click", () => checkout("paypal"));

  if (new URLSearchParams(location.search).get("cancelled") === "1") {
    $("msg").className = "msg";
    $("msg").textContent = "Payment cancelled. You can try again when ready.";
    $("msg").classList.remove("hidden");
  }

  fetchCatalog().then(fill).catch(() => {});
})();
