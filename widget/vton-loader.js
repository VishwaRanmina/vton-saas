(() => {
  "use strict";
  const script = document.currentScript;
  if (!script) return;
  const apiBase = (script.dataset.apiBase || "").replace(/\/+$/, "");
  const storeKey = script.dataset.storeKey || "";
  const mountSelector = script.dataset.mount || "";
  const deleteMinutes = Math.max(1, Number(script.dataset.deleteMinutes) || 15);
  if (!apiBase || !storeKey) return;

  const withTimeout = (promise, ms) => Promise.race([
    promise,
    new Promise((_, reject) => setTimeout(() => reject(new Error("timeout")), ms)),
  ]);
  const findBuyButton = () => document.querySelector(
    "#add-to-cart-btn, [data-add-to-cart], button[name='add'], input[name='add'][type='submit']"
  );
  const imageUrl = () => {
    const image = document.querySelector("#main-product-img, [data-vton-product-image]");
    return image ? image.currentSrc || image.src || "" : "";
  };
  const category = () => {
    const value = window.__VTON_GARMENT_CATEGORY__ ||
      document.querySelector("[data-vton-category]")?.getAttribute("data-vton-category");
    return value === "bottom" ? "bottom" : "top";
  };

  async function mount() {
    try {
      const health = await withTimeout(fetch(`${apiBase}/health`, { method: "GET" }), 3000);
      if (!health.ok) return;
    } catch {
      return;
    }
    const explicitMount = mountSelector ? document.querySelector(mountSelector) : null;
    const buyButton = mountSelector ? null : findBuyButton();
    if ((mountSelector && !explicitMount) || (!mountSelector && !buyButton)) return;

    const host = document.createElement("span");
    host.setAttribute("data-vton-loader-host", "");
    const shadow = host.attachShadow({ mode: "open" });
    const style = document.createElement("style");
    style.textContent = ":host{display:block;margin-top:10px}button{border:0;border-radius:10px;background:#141517;color:#fff;padding:10px 18px;font:700 13px system-ui;cursor:pointer}button:disabled{opacity:.65;cursor:wait}";
    shadow.appendChild(style);
    const trigger = document.createElement("button");
    trigger.type = "button";
    trigger.textContent = "Try On Now";
    trigger.setAttribute("aria-label", "Try On Now");
    shadow.appendChild(trigger);
    if (explicitMount) explicitMount.appendChild(host);
    else buyButton.insertAdjacentElement("afterend", host);

    let loading = false;
    let loaded = false;
    trigger.addEventListener("click", async () => {
      if (loading) return;
      if (loaded && window.VTONPlugin) {
        window.VTONPlugin.open({ garmentCategory: category(), garmentImageUrl: imageUrl() });
        return;
      }
      loading = true;
      trigger.disabled = true;
      const modalMount = document.createElement("span");
      modalMount.id = `vton-lazy-mount-${Math.random().toString(36).slice(2)}`;
      host.insertAdjacentElement("afterend", modalMount);
      window.VTON_LAZY_TRIGGER = trigger;
      const pluginUrl = script.dataset.pluginSrc || new URL("vton-plugin.js", script.src).href;
      const plugin = document.createElement("script");
      plugin.src = pluginUrl;
      plugin.defer = true;
      plugin.dataset.apiBase = apiBase;
      plugin.dataset.storeKey = storeKey;
      plugin.dataset.mount = `#${modalMount.id}`;
      plugin.dataset.deleteMinutes = String(deleteMinutes);
      plugin.dataset.sku = script.dataset.sku || "";
      plugin.dataset.variantId = script.dataset.variantId || "";
      plugin.onload = () => {
        loading = false;
        trigger.disabled = false;
        loaded = Boolean(window.VTONPlugin);
        if (loaded) window.VTONPlugin.open({ garmentCategory: category(), garmentImageUrl: imageUrl() });
        else host.remove();
      };
      plugin.onerror = () => {
        loading = false;
        host.remove();
        modalMount.remove();
      };
      document.head.appendChild(plugin);
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", mount, { once: true });
  } else {
    mount();
  }
})();
