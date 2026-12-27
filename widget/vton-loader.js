(() => {
  "use strict";

  const scriptEl = document.currentScript;
  if (!scriptEl) return;

  const API_BASE = (scriptEl.dataset.apiBase || "").replace(/\/+$/, "");
  const STORE_KEY = scriptEl.dataset.storeKey || "";
  const MOUNT_SELECTOR = scriptEl.dataset.mount || "#vton-mount";
  const DEFAULT_VARIANT_ID = scriptEl.dataset.variantId || "";
  const DEFAULT_SKU = scriptEl.dataset.sku || "";
  const HEALTH_TIMEOUT_MS = 3000;
  const TRYON_TIMEOUT_MS = 65000;

  if (!API_BASE || !STORE_KEY) return;

  function makeRandomHex(len) {
    const bytes = new Uint8Array(Math.ceil(len / 2));
    crypto.getRandomValues(bytes);
    return Array.from(bytes, (b) => b.toString(16).padStart(2, "0"))
      .join("")
      .slice(0, len);
  }

  function getSessionFingerprint() {
    const key = "vton_session_fp_v1";
    try {
      const existing = localStorage.getItem(key);
      if (existing && /^[0-9a-f]{64}$/i.test(existing)) return existing;
      const fresh = makeRandomHex(64);
      localStorage.setItem(key, fresh);
      return fresh;
    } catch {
      return makeRandomHex(64);
    }
  }

  async function fetchWithTimeout(url, options, timeoutMs) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    try {
      return await fetch(url, { ...options, signal: controller.signal });
    } finally {
      clearTimeout(timer);
    }
  }

  async function checkBackendHealthy() {
    try {
      const res = await fetchWithTimeout(
        `${API_BASE}/health`,
        { method: "GET" },
        HEALTH_TIMEOUT_MS
      );
      return res.ok;
    } catch {
      return false;
    }
  }

  function makeSafeIdempotencyKey() {
    if (typeof crypto.randomUUID === "function") return crypto.randomUUID();
    return `vton-${makeRandomHex(24)}`;
  }

  function getActiveVariantId() {
    const fromGlobal = window.__VTON_ACTIVE_VARIANT__;
    if (typeof fromGlobal === "string" && fromGlobal.length > 0) {
      return fromGlobal;
    }
    return DEFAULT_VARIANT_ID;
  }

  function getActiveSku() {
    const fromGlobal = window.__VTON_ACTIVE_SKU__;
    if (typeof fromGlobal === "string" && fromGlobal.trim().length > 0) {
      return fromGlobal.trim();
    }
    return DEFAULT_SKU.trim();
  }

  function getSelectedSize() {
    const fromGlobal = window.__VTON_ACTIVE_SIZE__;
    const valid = ["XS", "S", "M", "L", "XL", "XXL"];
    return valid.includes(fromGlobal) ? fromGlobal : "M";
  }

  function mountWidget() {
    const mount = document.querySelector(MOUNT_SELECTOR);
    if (!mount) return;

    const btn = document.createElement("button");
    btn.type = "button";
    btn.textContent = "Try On Virtually";
    btn.style.cssText =
      "padding:10px 18px;border:none;border-radius:8px;background:#111827;" +
      "color:#fff;font-weight:600;font-size:14px;cursor:pointer;";

    const panel = document.createElement("div");
    panel.style.cssText =
      "margin-top:12px;padding:12px;border:1px solid #e5e7eb;" +
      "border-radius:8px;font-size:13px;color:#111827;display:none;";

    const statusText = document.createElement("div");
    const metaText = document.createElement("div");
    metaText.style.cssText = "margin-top:6px;color:#4b5563;font-size:12px;";
    const previewLink = document.createElement("a");
    previewLink.target = "_blank";
    previewLink.rel = "noopener noreferrer";
    previewLink.style.cssText =
      "display:none;margin-top:6px;color:#2563eb;text-decoration:underline;";

    const previewImg = document.createElement("img");
    previewImg.alt = "Virtual try-on result";
    previewImg.style.cssText =
      "display:none;max-width:100%;margin-top:10px;border-radius:8px;" +
      "border:1px solid #e5e7eb;";

    panel.appendChild(statusText);
    panel.appendChild(metaText);
    panel.appendChild(previewLink);
    panel.appendChild(previewImg);
    mount.appendChild(btn);
    mount.appendChild(panel);

    btn.addEventListener("click", async () => {
      btn.disabled = true;
      btn.textContent = "Generating...";
      panel.style.display = "block";
      previewLink.style.display = "none";
      previewImg.style.display = "none";
      statusText.textContent = "Contacting VTON engine...";
      metaText.textContent = "";

      const body = {
        session_fingerprint: getSessionFingerprint(),
        model_source: "user_upload",
        selected_size: getSelectedSize(),
        idempotency_key: makeSafeIdempotencyKey(),
        simulate_failure: false,

      };
      if (window.__VTON_USER_IMAGE__) {
        body.user_image_base64 = window.__VTON_USER_IMAGE__;
      }
      if (window.__VTON_GARMENT_IMAGE__) {
        body.garment_image_base64 = window.__VTON_GARMENT_IMAGE__;
      }
      const activeSku = getActiveSku();
      const variantId = getActiveVariantId();
      if (activeSku) {
        body.external_sku = activeSku;
      } else if (variantId && /^[0-9a-f-]{36}$/i.test(variantId)) {
        body.variant_id = variantId;
      }

      try {
        const res = await fetchWithTimeout(
          `${API_BASE}/api/v1/tryon`,
          {
            method: "POST",
            headers: {
              "Content-Type": "application/json",
              "X-Publishable-Key": STORE_KEY,
            },
            body: JSON.stringify(body),
          },
          TRYON_TIMEOUT_MS
        );

        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
          statusText.textContent = data.detail || `Error (${res.status})`;
          return;
        }

        statusText.textContent =
          data.status === "success"
            ? data.cache_hit
              ? "Loaded instantly from cache (0 credits used)!"
              : "Try-on ready!"
            : `Failed safely: ${data.error_code || "unknown"} (refunded)`;

        metaText.textContent = [
          `provider=${data.provider_used || "-"}`,
          `reason=${data.route_reason || "-"}`,
          `credits=${data.credits_remaining ?? "unchanged"}`,
        ].join(" | ");

        if (
          typeof data.result_image_url === "string" &&
          /^https?:\/\//i.test(data.result_image_url)
        ) {
          previewLink.href = data.result_image_url;
          previewLink.textContent = data.result_image_url;
          previewLink.style.display = "inline-block";
        }
      } catch {
        statusText.textContent = "Try-on service busy. Please try again.";
      } finally {
        btn.disabled = false;
        btn.textContent = "Try On Virtually";
      }
    });
  }

  (async () => {
    const healthy = await checkBackendHealthy();
    if (!healthy) {
      console.warn("[VTON] Backend unavailable; skipping widget mount.");
      return;
    }
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", mountWidget, { once: true });
    } else {
      mountWidget();
    }
  })();
})();