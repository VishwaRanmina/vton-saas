(() => {
  "use strict";

  const scriptEl = document.currentScript;
  if (!scriptEl) return;

  const API_BASE = (scriptEl.dataset.apiBase || "").replace(/\/+$/, "");
  const STORE_KEY = scriptEl.dataset.storeKey || "";
  const MOUNT_SELECTOR = scriptEl.dataset.mount || "";
  const DEFAULT_SKU = scriptEl.dataset.sku || "";
  const HEALTH_TIMEOUT_MS = 3000;
  const TRYON_TIMEOUT_MS = 85000;

  if (!API_BASE || !STORE_KEY) return;

  const SHOULDER_CHART_CM = {
    XS: 41.0,
    S: 43.0,
    M: 45.0,
    L: 47.0,
    XL: 49.0,
    XXL: 51.5,
  };
  const VALID_SIZES = ["XS", "S", "M", "L", "XL", "XXL"];

  const CSS = `
    :host { all: initial; font-family: Inter, system-ui, -apple-system, sans-serif; }
    *, *::before, *::after { box-sizing: border-box; }
    .backdrop {
      position: fixed; inset: 0; z-index: 2147483000;
      background: rgba(0, 0, 0, 0.82); backdrop-filter: blur(4px);
      display: flex; align-items: center; justify-content: center;
      padding: 12px; overflow-y: auto;
    }
    .backdrop.hidden, .hidden { display: none !important; }
    .modal {
      width: 100%; max-width: 980px; max-height: 94vh;
      background: #0f1115; color: #f4f4f5;
      border: 1px solid #2a2e37; border-radius: 18px;
      box-shadow: 0 24px 70px rgba(0,0,0,0.65);
      display: flex; flex-direction: column; overflow: hidden;
    }
    .topbar {
      padding: 12px 18px; background: #181b21; border-bottom: 1px solid #2a2e37;
      display: flex; align-items: center; justify-content: space-between; gap: 12px;
      flex-wrap: wrap;
    }
    .prod-meta { display: flex; align-items: center; gap: 12px; min-width: 0; }
    .thumb {
      width: 40px; height: 48px; border-radius: 8px; object-fit: cover;
      border: 1px solid #3f3f46; background: #090a0c; flex-shrink: 0;
    }
    .prod-title { font-size: 14px; font-weight: 700; color: #fff; margin: 0; }
    .steps { font-size: 11px; color: #a1a1aa; display: flex; gap: 6px; margin-top: 2px; }
    .steps .active { color: #34d399; font-weight: 600; }
    .top-actions { display: flex; align-items: center; gap: 8px; }
    .timer {
      font-family: ui-monospace, SFMono-Regular, monospace; font-size: 11px;
      padding: 5px 10px; border-radius: 999px;
      background: rgba(16,185,129,0.12); color: #34d399;
      border: 1px solid rgba(16,185,129,0.32);
    }
    .icon-btn {
      width: 32px; height: 32px; border-radius: 8px; border: 0;
      background: #27272a; color: #e4e4e7; cursor: pointer; font-size: 14px;
    }
    .icon-btn:hover { background: rgba(239,68,68,0.22); color: #fca5a5; }
    .body { padding: 18px; overflow-y: auto; flex: 1; }
    .card {
      background: #181b21; border: 1px solid #2a2e37; border-radius: 14px;
      padding: 16px; margin-bottom: 14px;
    }
    .h4 { margin: 0 0 4px; font-size: 18px; font-weight: 700; color: #fff; }
    .sub { margin: 0 0 14px; font-size: 12px; color: #a1a1aa; }
    .lbl {
      display: flex; align-items: center; justify-content: space-between;
      font-size: 11px; font-weight: 700; text-transform: uppercase;
      letter-spacing: 0.06em; color: #e4e4e7; margin-bottom: 10px;
    }
    .hint { color: #34d399; font-weight: 500; text-transform: none; letter-spacing: 0; }
    .sizes { display: grid; grid-template-columns: repeat(6, 1fr); gap: 8px; }
    @media (max-width: 560px) { .sizes { grid-template-columns: repeat(3, 1fr); } }
    .sz-btn, .fit-btn {
      border: 1px solid #3f3f46; background: #0f1115; color: #e4e4e7;
      border-radius: 10px; cursor: pointer; transition: 0.15s;
    }
    .sz-btn { padding: 10px 0; font-size: 12px; font-weight: 700; }
    .sz-btn.active { background: #10b981; border-color: #34d399; color: #052e16; }
    .fits { display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; }
    @media (max-width: 620px) { .fits { grid-template-columns: 1fr; } }
    .fit-btn { padding: 12px; text-align: left; }
    .fit-btn.active { background: rgba(16,185,129,0.14); border-color: #34d399; }
    .fit-name { font-size: 13px; font-weight: 700; color: #fff; }
    .fit-desc { font-size: 11px; color: #a1a1aa; margin-top: 4px; line-height: 1.4; }
    .unit-toggle {
      display: inline-flex; background: #0f1115; border: 1px solid #3f3f46;
      border-radius: 8px; padding: 2px;
    }
    .unit-btn {
      border: 0; background: transparent; color: #a1a1aa; font-size: 11px;
      font-weight: 700; padding: 4px 10px; border-radius: 6px; cursor: pointer;
    }
    .unit-btn.active { background: #10b981; color: #052e16; }
    .slider-row { display: flex; align-items: center; gap: 12px; margin: 10px 0; }
    .range { flex: 1; accent-color: #10b981; }
    .num {
      width: 72px; padding: 6px 8px; border-radius: 8px; border: 1px solid #3f3f46;
      background: #0f1115; color: #fff; font-weight: 700; text-align: center;
    }
    .math-banner {
      display: flex; justify-content: space-between; align-items: center; gap: 8px;
      flex-wrap: wrap; padding: 8px 12px; border-radius: 10px; font-size: 12px;
      background: rgba(16,185,129,0.1); border: 1px solid rgba(16,185,129,0.3);
      color: #6ee7b7; margin-top: 8px;
    }
    .pill-free {
      font-size: 10px; font-weight: 700; padding: 2px 8px; border-radius: 999px;
      background: rgba(16,185,129,0.2); color: #6ee7b7;
    }
    .helper-toggle {
      margin-top: 12px; padding-top: 10px; border-top: 1px solid #2a2e37;
      background: none; border-left: 0; border-right: 0; border-bottom: 0;
      width: 100%; text-align: left; color: #34d399; font-size: 12px;
      font-weight: 600; cursor: pointer; display: flex; justify-content: space-between;
    }
    .helper-box {
      margin-top: 10px; padding: 12px; border-radius: 10px;
      background: #0f1115; border: 1px solid #2a2e37; font-size: 12px; color: #d4d4d8;
    }
    .htabs { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 10px; }
    .htab {
      border: 0; border-radius: 8px; padding: 6px 10px; font-size: 11px;
      font-weight: 600; cursor: pointer; background: transparent; color: #a1a1aa;
    }
    .htab.active { background: #27272a; color: #fff; }
    .est-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; margin-bottom: 10px; }
    .est-grid input, .est-grid select {
      width: 100%; padding: 6px 8px; border-radius: 8px; border: 1px solid #3f3f46;
      background: #181b21; color: #fff; font-size: 12px; margin-top: 4px;
    }
    .cam-stage {
      position: relative; border-radius: 10px; overflow: hidden;
      background: #000; aspect-ratio: 16/9; border: 1px solid #3f3f46; margin-top: 8px;
    }
    .cam-stage video { width: 100%; height: 100%; object-fit: cover; }
    .cam-line {
      position: absolute; top: 0; bottom: 0; width: 2px;
      background: #34d399; box-shadow: 0 0 8px #10b981;
    }
    .primary-btn {
      padding: 12px 20px; border: 0; border-radius: 12px; cursor: pointer;
      background: #10b981; color: #052e16; font-weight: 700; font-size: 13px;
    }
    .primary-btn:hover { background: #34d399; }
    .primary-btn:disabled { background: #3f3f46; color: #a1a1aa; cursor: not-allowed; }
    .ghost-btn {
      padding: 9px 14px; border: 1px solid #3f3f46; border-radius: 10px;
      background: #27272a; color: #f4f4f5; font-size: 12px; font-weight: 600; cursor: pointer;
    }
    .ghost-btn:hover { background: #3f3f46; }
    .danger-btn {
      width: 100%; padding: 10px; border-radius: 10px; font-size: 12px;
      font-weight: 600; cursor: pointer; background: rgba(239,68,68,0.1);
      color: #fca5a5; border: 1px solid rgba(239,68,68,0.35);
    }
    .row-end { display: flex; justify-content: flex-end; gap: 10px; }
    .step2-grid { display: grid; grid-template-columns: 7fr 5fr; gap: 16px; }
    @media (max-width: 720px) { .step2-grid { grid-template-columns: 1fr; } }
    .dropzone {
      display: block; border: 2px dashed #3f3f46; border-radius: 14px;
      background: #181b21; padding: 26px 16px; text-align: center; cursor: pointer;
    }
    .dropzone:hover { border-color: #10b981; }
    .notice {
      padding: 9px 12px; border-radius: 10px; font-size: 11px; line-height: 1.45;
      margin-top: 10px;
    }
    .notice.warn {
      background: rgba(245,158,11,0.1); border: 1px solid rgba(245,158,11,0.3);
      color: #fde68a;
    }
    .notice.safe {
      background: rgba(16,185,129,0.1); border: 1px solid rgba(16,185,129,0.3);
      color: #6ee7b7;
    }
    .preview-box {
      aspect-ratio: 3/4; border-radius: 12px; overflow: hidden;
      background: #0f1115; border: 1px solid #2a2e37;
      display: flex; align-items: center; justify-content: center;
      color: #71717a; font-size: 12px; text-align: center; padding: 10px;
    }
    .preview-box img { width: 100%; height: 100%; object-fit: cover; }
    .chips { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px; }
    .chip {
      font-size: 10px; font-weight: 700; padding: 3px 8px; border-radius: 999px;
      border: 1px solid;
    }
    .chip.ok { background: rgba(16,185,129,0.14); color: #6ee7b7; border-color: rgba(16,185,129,0.35); }
    .chip.bad { background: rgba(245,158,11,0.14); color: #fde68a; border-color: rgba(245,158,11,0.35); }
    .consent {
      display: flex; align-items: flex-start; gap: 10px; font-size: 12px;
      color: #d4d4d8; background: #181b21; border: 1px solid #2a2e37;
      border-radius: 12px; padding: 12px; margin: 14px 0; cursor: pointer;
    }
    .consent input { accent-color: #10b981; margin-top: 2px; width: 16px; height: 16px; }
    .scan-grid {
      display: grid; grid-template-columns: 1fr 1fr; gap: 14px;
      max-width: 560px; margin: 16px auto;
    }
    .scan-frame {
      position: relative; aspect-ratio: 3/4; border-radius: 14px; overflow: hidden;
      background: #0b0c0f; border: 1px solid rgba(16,185,129,0.45);
    }
    .scan-frame img { width: 100%; height: 100%; object-fit: cover; }
    @keyframes scanMove { 0% { top: 4%; } 50% { top: 93%; } 100% { top: 4%; } }
    .laser {
      position: absolute; left: 0; right: 0; height: 3px;
      background: linear-gradient(90deg, transparent, #10b981, #6ee7b7, #10b981, transparent);
      box-shadow: 0 0 18px 3px rgba(16,185,129,0.75);
      animation: scanMove 2s ease-in-out infinite;
    }
    .scan-tag {
      position: absolute; bottom: 8px; left: 8px; right: 8px; text-align: center;
      font-size: 10px; font-weight: 700; padding: 4px 6px; border-radius: 8px;
      background: rgba(0,0,0,0.72); color: #6ee7b7;
    }
    .err-box {
      max-width: 520px; margin: 14px auto 0; padding: 16px; text-align: center;
      border-radius: 14px; background: rgba(239,68,68,0.1);
      border: 1px solid rgba(239,68,68,0.4);
    }
    .res-grid { display: grid; grid-template-columns: 7fr 5fr; gap: 18px; align-items: start; }
    @media (max-width: 780px) { .res-grid { grid-template-columns: 1fr; } }
    .compare {
      position: relative; aspect-ratio: 3/4; max-height: 520px; width: 100%;
      border-radius: 14px; overflow: hidden; background: #0b0c0f;
      border: 1px solid #2a2e37; user-select: none; touch-action: none;
    }
    .compare img {
      position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover;
    }
    .divider {
      position: absolute; top: 0; bottom: 0; width: 2px; background: #10b981;
      z-index: 3; pointer-events: none;
    }
    .handle {
      position: absolute; top: 50%; transform: translate(-50%, -50%);
      width: 38px; height: 38px; border-radius: 999px;
      background: #10b981; color: #052e16; font-weight: 800; font-size: 14px;
      display: flex; align-items: center; justify-content: center;
      box-shadow: 0 6px 20px rgba(16,185,129,0.5); z-index: 4; pointer-events: none;
    }
    .corner-badge {
      position: absolute; top: 10px; z-index: 5; font-size: 10px; font-weight: 800;
      text-transform: uppercase; padding: 3px 8px; border-radius: 6px;
    }
    .side-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
    .side-frame {
      position: relative; aspect-ratio: 3/4; border-radius: 12px; overflow: hidden;
      background: #0b0c0f; border: 1px solid #2a2e37;
    }
    .side-frame img { width: 100%; height: 100%; object-fit: cover; }
    .summary-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
    .sum-item {
      background: #0f1115; border: 1px solid #27272a; border-radius: 10px; padding: 9px;
    }
    .sum-k { font-size: 10px; color: #a1a1aa; }
    .sum-v { font-size: 12px; font-weight: 700; color: #fff; margin-top: 2px; }
    .fb-row { display: flex; gap: 8px; }
    .fb-btn {
      flex: 1; padding: 9px; border-radius: 9px; border: 1px solid #3f3f46;
      background: #27272a; color: #e4e4e7; font-size: 12px; font-weight: 600; cursor: pointer;
    }
    .fb-chip {
      padding: 4px 9px; border-radius: 999px; border: 1px solid #3f3f46;
      background: #0f1115; color: #d4d4d8; font-size: 10px; cursor: pointer;
    }
    .fb-chip:hover { border-color: #f87171; }
    .mock-banner {
      padding: 12px; border-radius: 10px; background: #0f1115;
      border: 1px dashed #34d399; color: #6ee7b7; font-size: 12px; text-align: center;
      position: absolute; inset: 16px; display: flex; flex-direction: column;
      align-items: center; justify-content: center; gap: 8px; z-index: 6;
    }
    .meta-line { font-size: 11px; color: #a1a1aa; word-break: break-all; margin-top: 8px; }
  `;

  function makeHex(len) {
    const b = new Uint8Array(Math.ceil(len / 2));
    crypto.getRandomValues(b);
    return Array.from(b, (x) => x.toString(16).padStart(2, "0"))
      .join("")
      .slice(0, len);
  }

  function getSessionFingerprint() {
    const k = "vton_session_fp_v1";
    try {
      const existing = localStorage.getItem(k);
      if (existing && /^[0-9a-f]{64}$/i.test(existing)) return existing;
      const fresh = makeHex(64);
      localStorage.setItem(k, fresh);
      return fresh;
    } catch {
      return makeHex(64);
    }
  }

  function makeIdempotencyKey() {
    if (typeof crypto.randomUUID === "function") return crypto.randomUUID();
    return `vton-${makeHex(24)}`;
  }

  async function fetchWithTimeout(url, opts, ms) {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), ms);
    try {
      return await fetch(url, { ...opts, signal: ctrl.signal });
    } finally {
      clearTimeout(timer);
    }
  }

  async function checkBackendHealthy() {
    try {
      const r = await fetchWithTimeout(`${API_BASE}/health`, { method: "GET" }, HEALTH_TIMEOUT_MS);
      return r.ok;
    } catch {
      return false;
    }
  }

  async function urlToDataUrl(url) {
    if (!url) return "";
    if (url.startsWith("data:")) return url;
    const res = await fetch(url);
    const blob = await res.blob();
    return await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result || ""));
      reader.onerror = () => reject(new Error("Could not read garment image."));
      reader.readAsDataURL(blob);
    });
  }

  function initShadowPlugin() {
    const host = document.createElement("div");
    host.id = "vton-plugin-host";
    document.body.appendChild(host);
    const root = host.attachShadow({ mode: "open" });

    const style = document.createElement("style");
    style.textContent = CSS;
    root.appendChild(style);

    const wrap = document.createElement("div");
    wrap.innerHTML = `
      <div id="backdrop" class="backdrop hidden">
        <div class="modal" role="dialog" aria-modal="true">
          <div class="topbar">
            <div class="prod-meta">
              <img id="m-thumb" class="thumb hidden" alt="Garment" />
              <div>
                <h3 id="m-title" class="prod-title">Virtual Try-On</h3>
                <div class="steps">
                  <span id="p1" class="active">1. Fit Setup</span>
                  <span>→</span>
                  <span id="p2">2. Your Photo</span>
                  <span>→</span>
                  <span id="p3">3. AI Scan &amp; Try-On</span>
                </div>
              </div>
            </div>
            <div class="top-actions">
              <span id="m-timer" class="timer">Auto-deletes in 30:00</span>
              <button id="m-close" class="icon-btn" title="Wipe photo & close">✕</button>
            </div>
          </div>

          <div class="body">
            <section id="s1">
              <h4 class="h4">Configure Your Fit Requirements</h4>
              <p class="sub">Select size, fit style, and shoulder width (urahis size) for realistic proportions.</p>

              <div class="card">
                <div class="lbl">
                  <span>1. Select Size</span>
                  <span id="chart-hint" class="hint">Chart M Shoulder: 45.0 cm</span>
                </div>
                <div id="sizes-box" class="sizes"></div>
              </div>

              <div class="card">
                <div class="lbl"><span>2. Preferred Fit Style</span></div>
                <div class="fits">
                  <button type="button" class="fit-btn" data-fit="Slim Fit">
                    <div class="fit-name">Slim Fit</div>
                    <div class="fit-desc">Close to torso &amp; shoulders with a sharp tailored look.</div>
                  </button>
                  <button type="button" class="fit-btn active" data-fit="Normal Fit">
                    <div class="fit-name">Normal Fit</div>
                    <div class="fit-desc">Clean everyday drape with balanced breathing room.</div>
                  </button>
                  <button type="button" class="fit-btn" data-fit="Oversize">
                    <div class="fit-name">Oversize</div>
                    <div class="fit-desc">Relaxed boxy cut with slightly dropped shoulders.</div>
                  </button>
                </div>
              </div>

              <div class="card">
                <div class="lbl">
                  <span>3. Shoulder Width (Urahis Size)</span>
                  <div class="unit-toggle">
                    <button type="button" id="u-in" class="unit-btn active">in</button>
                    <button type="button" id="u-cm" class="unit-btn">cm</button>
                  </div>
                </div>
                <div class="slider-row">
                  <input id="sh-range" class="range" type="range" min="14.5" max="22" step="0.1" value="17.5" />
                  <input id="sh-input" class="num" type="number" step="0.1" value="17.5" />
                  <span id="sh-unit" style="font-size:12px;color:#a1a1aa;width:24px;">in</span>
                </div>
                <div class="math-banner">
                  <span id="math-text">Chart M: 45.0 cm vs Yours: 44.5 cm → Natural match</span>
                  <span class="pill-free">Rs. 0 Fit Math</span>
                </div>

                <button type="button" id="h-toggle" class="helper-toggle">
                  <span>Don't know your shoulder width? Measure it easily</span>
                  <span id="h-arrow">▼</span>
                </button>
                <div id="h-body" class="helper-box hidden">
                  <div class="htabs">
                    <button type="button" class="htab active" data-t="guide">3-Step Guide</button>
                    <button type="button" class="htab" data-t="est">Instant Estimator</button>
                    <button type="button" class="htab" data-t="cam">Live Camera Guide</button>
                  </div>
                  <div id="ht-guide">
                    <p><strong>1.</strong> Lay a well-fitting shirt flat on a table or bed.</p>
                    <p><strong>2.</strong> Smooth wrinkles across the upper shoulders without stretching.</p>
                    <p><strong>3.</strong> Measure straight across from left shoulder seam to right shoulder seam.</p>
                  </div>
                  <div id="ht-est" class="hidden">
                    <div class="est-grid">
                      <label>Height (cm)<input id="e-h" type="number" value="172" min="140" max="210" /></label>
                      <label>Weight (kg)<input id="e-w" type="number" value="66" min="35" max="150" /></label>
                      <label>Usual Size
                        <select id="e-s">
                          <option value="S">S</option>
                          <option value="M" selected>M</option>
                          <option value="L">L</option>
                          <option value="XL">XL</option>
                        </select>
                      </label>
                    </div>
                    <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
                      <span id="e-out">Estimated: 44.8 cm (17.6")</span>
                      <button type="button" id="e-apply" class="primary-btn" style="padding:7px 12px;font-size:11px;">Apply Estimate</button>
                    </div>
                  </div>
                  <div id="ht-cam" class="hidden">
                    <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
                      <span style="font-size:11px;color:#a1a1aa;">Align both emerald lines with your outer shoulder edges.</span>
                      <button type="button" id="cam-start" class="ghost-btn" style="padding:6px 10px;font-size:11px;">Enable Camera</button>
                    </div>
                    <div id="cam-msg" class="notice warn hidden"></div>
                    <div id="cam-stage" class="cam-stage hidden">
                      <video id="cam-vid" autoplay playsinline muted></video>
                      <div id="cam-l" class="cam-line" style="left:30%;"></div>
                      <div id="cam-r" class="cam-line" style="left:70%;"></div>
                    </div>
                    <div id="cam-ctrls" class="hidden" style="display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:8px;">
                      <label style="font-size:11px;color:#a1a1aa;">Left Guide<input id="cam-lr" type="range" min="10" max="48" value="30" class="range" style="width:100%;" /></label>
                      <label style="font-size:11px;color:#a1a1aa;">Right Guide<input id="cam-rr" type="range" min="52" max="90" value="70" class="range" style="width:100%;" /></label>
                    </div>
                  </div>
                </div>
              </div>

              <div class="row-end">
                <button type="button" id="to-s2" class="primary-btn">Next: Upload Your Photo →</button>
              </div>
            </section>

            <section id="s2" class="hidden">
              <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:12px;">
                <div>
                  <h4 class="h4">Upload a Clean Front-View Photo</h4>
                  <p class="sub" style="margin:0;">Good lighting • Arms relaxed • Single garment view</p>
                </div>
                <button type="button" id="back-s1" class="ghost-btn">← Edit Fit</button>
              </div>

              <div class="step2-grid">
                <div>
                  <label class="dropzone">
                    <input id="user-file" type="file" accept="image/jpeg,image/png,image/webp,image/avif" class="hidden" />
                    <div style="font-size:14px;font-weight:700;color:#fff;">Tap to Upload Front-View Photo</div>
                    <div style="font-size:11px;color:#a1a1aa;margin-top:4px;">JPG, PNG, WebP or AVIF (auto-converted on server)</div>
                  </label>

                  <label id="garment-fallback-wrap" class="dropzone hidden" style="margin-top:10px;padding:14px;">
                    <input id="garment-file" type="file" accept="image/jpeg,image/png,image/webp,image/avif" class="hidden" />
                    <div style="font-size:12px;font-weight:700;color:#34d399;">+ Attach Garment Photo (needed for Real AI mode)</div>
                    <div id="garment-file-name" style="font-size:11px;color:#a1a1aa;margin-top:2px;">Optional in Mock mode</div>
                  </label>

                  <div class="notice warn">
                    <strong>Not 100% accurate:</strong> AI preview shows estimated visual fit and styling, not an exact tailoring guarantee.
                  </div>
                  <div class="notice safe">
                    <strong>Auto-Delete Privacy:</strong> Photo previews stay in memory during this session and are wiped on close or after 30 minutes.
                  </div>
                </div>

                <div class="card" style="margin:0;">
                  <div class="preview-box">
                    <span id="up-empty">Your photo preview will appear here</span>
                    <img id="up-img" class="hidden" alt="User preview" />
                  </div>
                  <div id="q-chips" class="chips hidden"></div>
                  <div id="q-warn" class="notice warn hidden"></div>
                </div>
              </div>

              <label class="consent">
                <input id="consent" type="checkbox" />
                <span>I confirm this is my photo (or I have permission) and I'm 18+.</span>
              </label>

              <div class="row-end">
                <button type="button" id="run-btn" class="primary-btn" disabled>Scan Body &amp; Generate Try-On</button>
              </div>
            </section>

            <section id="s3" class="hidden">
              <div style="text-align:center;">
                <h4 id="scan-head" class="h4">Scanning body proportions &amp; preparing try-on...</h4>
                <p id="scan-sub" class="sub">Protected by server-side rate limits, spend caps &amp; atomic billing</p>
              </div>
              <div class="scan-grid">
                <div class="scan-frame">
                  <img id="sc-person" alt="User" />
                  <div class="laser"></div>
                  <div class="scan-tag">User Photo • Body Scan</div>
                </div>
                <div class="scan-frame">
                  <img id="sc-garment" alt="Garment" />
                  <div class="laser" style="animation-delay:0.6s;"></div>
                  <div class="scan-tag">Garment • Protected Transfer</div>
                </div>
              </div>
              <div id="err-box" class="err-box hidden">
                <div style="font-size:14px;font-weight:700;color:#fca5a5;margin-bottom:6px;">Try-On Generation Failed Safely</div>
                <div id="err-detail" style="font-size:12px;color:#fecaca;margin-bottom:12px;"></div>
                <div style="display:flex;justify-content:center;gap:8px;flex-wrap:wrap;">
                  <button type="button" id="retry-btn" class="primary-btn">Retry</button>
                  <button type="button" id="err-back" class="ghost-btn">Change Photo</button>
                </div>
              </div>
            </section>

            <section id="s4" class="hidden">
              <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:14px;">
                <div>
                  <h4 class="h4">Your Virtual Try-On Result</h4>
                  <p class="sub" style="margin:0;">Face, body proportions &amp; original background locked server-side</p>
                </div>
                <div class="unit-toggle">
                  <button type="button" id="v-slider" class="unit-btn active">Slider</button>
                  <button type="button" id="v-side" class="unit-btn">Side-by-Side</button>
                </div>
              </div>

              <div class="res-grid">
                <div>
                  <div id="slider-view" class="compare">
                    <img id="r-after" alt="AI Result" />
                    <img id="r-before" alt="Original" style="clip-path:inset(0 50% 0 0);z-index:2;" />
                    <div id="r-div" class="divider" style="left:50%;"></div>
                    <div id="r-hdl" class="handle" style="left:50%;">⇆</div>
                    <span class="corner-badge" style="left:10px;background:rgba(0,0,0,0.75);color:#e4e4e7;">Original</span>
                    <span class="corner-badge" style="right:10px;background:#10b981;color:#052e16;">AI Try-On</span>
                    <div id="mock-banner" class="mock-banner hidden">
                      <strong id="mock-title">Mock / Preview Result Ready</strong>
                      <span id="mock-desc" style="color:#d4d4d8;"></span>
                    </div>
                  </div>
                  <div id="side-view" class="side-grid hidden">
                    <div class="side-frame">
                      <img id="sb-before" alt="Original" />
                      <span class="corner-badge" style="left:8px;background:rgba(0,0,0,0.75);color:#e4e4e7;">Original</span>
                    </div>
                    <div class="side-frame" style="border-color:rgba(16,185,129,0.5);">
                      <img id="sb-after" alt="AI Result" />
                      <span class="corner-badge" style="left:8px;background:#10b981;color:#052e16;">AI Try-On</span>
                    </div>
                  </div>
                  <div id="meta-line" class="meta-line"></div>
                </div>

                <div>
                  <div class="card">
                    <div class="lbl" style="color:#34d399;"><span>Body Scan &amp; Fit Summary</span></div>
                    <div id="sum-grid" class="summary-grid"></div>
                    <p id="fit-note" style="font-size:11px;color:#d4d4d8;margin:10px 0 0;padding-top:10px;border-top:1px solid #2a2e37;line-height:1.45;"></p>
                  </div>

                  <div class="card">
                    <div class="lbl"><span>How does this result look?</span></div>
                    <div class="fb-row">
                      <button type="button" id="fb-up" class="fb-btn">👍 Looks Realistic</button>
                      <button type="button" id="fb-down" class="fb-btn">👎 Needs Work</button>
                    </div>
                    <div id="fb-chips" class="chips hidden">
                      <button type="button" class="fb-chip" data-r="Face changed">Face changed</button>
                      <button type="button" class="fb-chip" data-r="Background changed">Background changed</button>
                      <button type="button" class="fb-chip" data-r="Wrong fit/size">Wrong fit/size</button>
                      <button type="button" class="fb-chip" data-r="Color/logo off">Color/logo off</button>
                      <button type="button" class="fb-chip" data-r="Hands/arms weird">Hands/arms weird</button>
                    </div>
                    <div id="fb-done" class="hidden" style="margin-top:8px;font-size:11px;color:#34d399;">✓ Feedback logged.</div>
                  </div>

                  <button type="button" id="add-bag" class="primary-btn" style="width:100%;margin-bottom:8px;">Add Size M to Bag</button>
                  <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-bottom:8px;">
                    <button type="button" id="dl-btn" class="ghost-btn">Download</button>
                    <button type="button" id="again-btn" class="ghost-btn">Try Another Fit</button>
                  </div>
                  <button type="button" id="wipe-btn" class="danger-btn">Wipe Photo &amp; Close</button>
                </div>
              </div>
            </section>
          </div>
        </div>
      </div>
    `;
    root.appendChild(wrap);

    const $ = (id) => root.getElementById(id);

    const state = {
      sku: DEFAULT_SKU,
      title: "Virtual Try-On",
      price: 0,
      garmentDataUrl: "",
      size: "M",
      fitStyle: "Normal Fit",
      unit: "in",
      shoulderIn: 17.5,
      userDataUrl: "",
      resultUrl: "",
      scanSummary: null,
      timerSec: 1800,
      timerId: null,
      camStream: null,
    };

    const getShoulderCm = () => state.shoulderIn * 2.54;

    function stopCam() {
      if (state.camStream) {
        state.camStream.getTracks().forEach((t) => t.stop());
        state.camStream = null;
      }
      $("cam-stage").classList.add("hidden");
      $("cam-ctrls").classList.add("hidden");
    }

    function setStep(n) {
      [1, 2, 3, 4].forEach((i) => $(`s${i}`).classList.toggle("hidden", i !== n));
      $("p1").className = n === 1 ? "active" : "";
      $("p2").className = n === 2 ? "active" : "";
      $("p3").className = n >= 3 ? "active" : "";
    }

    function updateTimer() {
      const m = String(Math.floor(state.timerSec / 60)).padStart(2, "0");
      const s = String(state.timerSec % 60).padStart(2, "0");
      $("m-timer").textContent = `Auto-deletes in ${m}:${s}`;
    }

    function startTimer() {
      clearInterval(state.timerId);
      state.timerSec = 1800;
      updateTimer();
      state.timerId = setInterval(() => {
        state.timerSec -= 1;
        updateTimer();
        if (state.timerSec <= 0) wipeAndClose();
      }, 1000);
    }

    function wipeAndClose() {
      clearInterval(state.timerId);
      stopCam();
      state.userDataUrl = "";
      state.resultUrl = "";
      state.scanSummary = null;
      $("user-file").value = "";
      $("up-img").src = "";
      $("up-img").classList.add("hidden");
      $("up-empty").classList.remove("hidden");
      $("q-chips").classList.add("hidden");
      $("q-warn").classList.add("hidden");
      $("consent").checked = false;
      $("r-before").src = "";
      $("r-after").src = "";
      $("sb-before").src = "";
      $("sb-after").src = "";
      $("backdrop").classList.add("hidden");
      syncRunBtn();
    }

    function syncStep1() {
      const box = $("sizes-box");
      box.textContent = "";
      VALID_SIZES.forEach((sz) => {
        const b = document.createElement("button");
        b.type = "button";
        b.textContent = sz;
        b.className = `sz-btn${state.size === sz ? " active" : ""}`;
        b.addEventListener("click", () => {
          state.size = sz;
          syncStep1();
        });
        box.appendChild(b);
      });

      root.querySelectorAll(".fit-btn").forEach((b) => {
        b.classList.toggle("active", b.dataset.fit === state.fitStyle);
      });

      const rng = $("sh-range");
      const inp = $("sh-input");
      if (state.unit === "in") {
        rng.min = "14.5";
        rng.max = "22";
        rng.step = "0.1";
        rng.value = state.shoulderIn.toFixed(1);
        inp.value = state.shoulderIn.toFixed(1);
        $("sh-unit").textContent = "in";
      } else {
        const cm = getShoulderCm();
        rng.min = "37";
        rng.max = "56";
        rng.step = "0.5";
        rng.value = cm.toFixed(1);
        inp.value = cm.toFixed(1);
        $("sh-unit").textContent = "cm";
      }
      $("u-in").classList.toggle("active", state.unit === "in");
      $("u-cm").classList.toggle("active", state.unit === "cm");

      const chart = SHOULDER_CHART_CM[state.size] || 45.0;
      const mine = getShoulderCm();
      const diff = chart - mine;
      const verdict =
        diff < -1.5
          ? "May feel snug across shoulders"
          : diff > 2.5
            ? "Relaxed / roomy shoulder drop"
            : "Natural match";
      $("chart-hint").textContent = `Chart ${state.size} Shoulder: ${chart.toFixed(1)} cm`;
      $("math-text").textContent =
        `Chart ${state.size}: ${chart.toFixed(1)} cm vs Yours: ${mine.toFixed(1)} cm → ${verdict}`;
    }

    function calcEstCm() {
      const h = parseFloat($("e-h").value) || 172;
      const w = parseFloat($("e-w").value) || 66;
      const sz = $("e-s").value;
      const base = SHOULDER_CHART_CM[sz] || 45.0;
      const cm = Math.max(37, Math.min(56, base + (h - 170) * 0.08 + (w - 65) * 0.06));
      $("e-out").textContent = `Estimated: ${cm.toFixed(1)} cm (${(cm / 2.54).toFixed(1)}")`;
      return cm;
    }

    function syncRunBtn() {
      $("run-btn").disabled = !(state.userDataUrl && $("consent").checked);
    }

    function addQualityChip(parent, text, ok) {
      const sp = document.createElement("span");
      sp.className = `chip ${ok ? "ok" : "bad"}`;
      sp.textContent = text;
      parent.appendChild(sp);
    }

    function analyzeQuality(dataUrl) {
      const img = new Image();
      img.onload = () => {
        const c = document.createElement("canvas");
        const sw = 128;
        const sh = 128;
        c.width = sw;
        c.height = sh;
        const ctx = c.getContext("2d");
        ctx.drawImage(img, 0, 0, sw, sh);
        const px = ctx.getImageData(0, 0, sw, sh).data;
        const gray = new Float32Array(sw * sh);
        let sum = 0;
        for (let i = 0, p = 0; i < px.length; i += 4, p += 1) {
          const lum = 0.299 * px[i] + 0.587 * px[i + 1] + 0.114 * px[i + 2];
          gray[p] = lum;
          sum += lum;
        }
        const avg = sum / (sw * sh);
        let ls = 0;
        let lq = 0;
        let n = 0;
        for (let y = 1; y < sh - 1; y += 1) {
          for (let x = 1; x < sw - 1; x += 1) {
            const k = y * sw + x;
            const lap =
              -4 * gray[k] + gray[k - 1] + gray[k + 1] + gray[k - sw] + gray[k + sw];
            ls += lap;
            lq += lap * lap;
            n += 1;
          }
        }
        const mean = ls / n;
        const varLap = lq / n - mean * mean;
        const lightOk = avg >= 50 && avg <= 230;
        const sharpOk = varLap >= 90;
        const resOk = img.width >= 400 && img.height >= 400;

        const chips = $("q-chips");
        chips.textContent = "";
        chips.classList.remove("hidden");
        addQualityChip(chips, `Lighting: ${lightOk ? "Good" : avg < 50 ? "Dark" : "Bright"}`, lightOk);
        addQualityChip(chips, `Sharpness: ${sharpOk ? "Clear" : "Soft"}`, sharpOk);
        addQualityChip(chips, `${img.width}×${img.height}px`, resOk);

        const warn = $("q-warn");
        if (!lightOk || !sharpOk || !resOk) {
          warn.textContent =
            "Tip: A sharper, well-lit waist-up front photo gives the cleanest fit.";
          warn.classList.remove("hidden");
        } else {
          warn.classList.add("hidden");
        }
      };
      img.src = dataUrl;
    }

    function setSliderPct(pct) {
      const p = Math.max(2, Math.min(98, pct));
      $("r-before").style.clipPath = `inset(0 ${100 - p}% 0 0)`;
      $("r-div").style.left = `${p}%`;
      $("r-hdl").style.left = `${p}%`;
    }

    function makeSumCard(parent, k, v) {
      const box = document.createElement("div");
      box.className = "sum-item";
      const kd = document.createElement("div");
      kd.className = "sum-k";
      kd.textContent = k;
      const vd = document.createElement("div");
      vd.className = "sum-v";
      vd.textContent = v;
      box.appendChild(kd);
      box.appendChild(vd);
      parent.appendChild(box);
    }

    async function runTryOn() {
      setStep(3);
      $("sc-person").src = state.userDataUrl;
      $("sc-garment").src = state.garmentDataUrl || state.userDataUrl;
      $("err-box").classList.add("hidden");
      $("scan-head").textContent = "Scanning body & generating virtual try-on...";
      $("scan-sub").textContent =
        `${state.size} • ${state.fitStyle} • ${getShoulderCm().toFixed(1)} cm`;

      const body = {
        session_fingerprint: getSessionFingerprint(),
        model_source: "user_upload",
        selected_size: state.size,
        fit_style: state.fitStyle,
        shoulder_cm: Number(getShoulderCm().toFixed(1)),
        idempotency_key: makeIdempotencyKey(),
        simulate_failure: false,
        user_image_base64: state.userDataUrl,
      };
      if (state.sku) body.external_sku = state.sku;
      if (state.garmentDataUrl) body.garment_image_base64 = state.garmentDataUrl;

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
          throw new Error(data.detail || `Request blocked (HTTP ${res.status})`);
        }
        if (data.status !== "success") {
          const bal = data.credits_remaining ?? "unchanged";
          throw new Error(
            `${data.error_code || "PROVIDER_ERROR"} — credit safely refunded (balance: ${bal})`
          );
        }

        state.resultUrl = data.result_image_url || "";
        state.scanSummary = data.scan_summary || null;

        $("r-before").src = state.userDataUrl;
        $("sb-before").src = state.userDataUrl;
        $("mock-banner").classList.add("hidden");

        $("r-after").onerror = () => {
          $("mock-banner").classList.remove("hidden");
          $("mock-title").textContent = data.cache_hit
            ? "Cache Hit (0 credits used) — Mock Mode"
            : "Try-On Pipeline Passed (Mock Mode)";
          $("mock-desc").textContent =
            "Set MOCK_AI_MODE=false with active Gemini/FASHN quota to render the real photo here.";
        };
        $("r-after").src = state.resultUrl;
        $("sb-after").src = state.resultUrl;

        const sg = $("sum-grid");
        sg.textContent = "";
        const s = state.scanSummary || {};
        makeSumCard(sg, "Body Type", s.body_type || "Server scan ready");
        makeSumCard(
          sg,
          "Shoulders",
          `${s.shoulder_profile || "User input"} (${getShoulderCm().toFixed(1)} cm)`
        );
        makeSumCard(sg, "Applied Size", state.size);
        makeSumCard(sg, "Fit Style", state.fitStyle);

        $("fit-note").textContent =
          s.fit_assessment ||
          `Configured for ${state.size} ${state.fitStyle} (${getShoulderCm().toFixed(1)} cm).`;

        $("meta-line").textContent = [
          data.cache_hit ? "cache=HIT (0 credits)" : "cache=MISS",
          `provider=${data.provider_used || "-"}`,
          `route=${data.route_reason || "-"}`,
          `credits=${data.credits_remaining ?? "unchanged"}`,
        ].join(" | ");

        $("add-bag").textContent = state.price
          ? `Add Size ${state.size} to Bag — LKR ${state.price.toLocaleString()}`
          : `Add Size ${state.size} to Bag`;
        $("fb-chips").classList.add("hidden");
        $("fb-done").classList.add("hidden");
        setSliderPct(50);
        setStep(4);
      } catch (err) {
        $("scan-head").textContent = "Generation Paused";
        $("scan-sub").textContent = "No fake overlay created — credits remain protected.";
        $("err-detail").textContent = err.message || "Service busy. Please try again.";
        $("err-box").classList.remove("hidden");
      }
    }

    // Bind events
    root.querySelectorAll(".fit-btn").forEach((b) => {
      b.addEventListener("click", () => {
        state.fitStyle = b.dataset.fit;
        syncStep1();
      });
    });
    $("u-in").addEventListener("click", () => {
      state.unit = "in";
      syncStep1();
    });
    $("u-cm").addEventListener("click", () => {
      state.unit = "cm";
      syncStep1();
    });
    function handleShoulder(val) {
      const n = parseFloat(val);
      if (Number.isNaN(n)) return;
      state.shoulderIn =
        state.unit === "in"
          ? Math.max(14.5, Math.min(22, n))
          : Math.max(14.5, Math.min(22, n / 2.54));
      syncStep1();
    }
    $("sh-range").addEventListener("input", (e) => handleShoulder(e.target.value));
    $("sh-input").addEventListener("change", (e) => handleShoulder(e.target.value));

    $("h-toggle").addEventListener("click", () => {
      const body = $("h-body");
      body.classList.toggle("hidden");
      $("h-arrow").textContent = body.classList.contains("hidden") ? "▼" : "▲";
    });
    root.querySelectorAll(".htab").forEach((btn) => {
      btn.addEventListener("click", () => {
        const t = btn.dataset.t;
        root.querySelectorAll(".htab").forEach((b) => b.classList.toggle("active", b === btn));
        ["guide", "est", "cam"].forEach((k) => $(`ht-${k}`).classList.toggle("hidden", k !== t));
        if (t !== "cam") stopCam();
      });
    });
    ["e-h", "e-w", "e-s"].forEach((id) => $(id).addEventListener("input", calcEstCm));
    $("e-apply").addEventListener("click", () => {
      state.shoulderIn = calcEstCm() / 2.54;
      syncStep1();
    });

    $("cam-start").addEventListener("click", async () => {
      $("cam-msg").classList.add("hidden");
      try {
        const stream = await navigator.mediaDevices.getUserMedia({
          video: { facingMode: "user" },
        });
        state.camStream = stream;
        $("cam-vid").srcObject = stream;
        $("cam-stage").classList.remove("hidden");
        $("cam-ctrls").classList.remove("hidden");
      } catch {
        $("cam-msg").textContent =
          "Camera unavailable. Use the 3-Step Guide or Instant Estimator instead.";
        $("cam-msg").classList.remove("hidden");
      }
    });
    $("cam-lr").addEventListener("input", (e) => {
      $("cam-l").style.left = `${e.target.value}%`;
    });
    $("cam-rr").addEventListener("input", (e) => {
      $("cam-r").style.left = `${e.target.value}%`;
    });

    $("to-s2").addEventListener("click", () => {
      stopCam();
      setStep(2);
    });
    $("back-s1").addEventListener("click", () => setStep(1));
    $("m-close").addEventListener("click", wipeAndClose);
    $("wipe-btn").addEventListener("click", wipeAndClose);
    $("again-btn").addEventListener("click", () => setStep(1));
    $("err-back").addEventListener("click", () => setStep(2));
    $("retry-btn").addEventListener("click", runTryOn);
    $("run-btn").addEventListener("click", runTryOn);
    $("consent").addEventListener("change", syncRunBtn);

    $("user-file").addEventListener("change", (e) => {
      const f = e.target.files && e.target.files[0];
      if (!f) return;
      const reader = new FileReader();
      reader.onload = () => {
        state.userDataUrl = String(reader.result || "");
        $("up-img").src = state.userDataUrl;
        $("up-img").classList.remove("hidden");
        $("up-empty").classList.add("hidden");
        analyzeQuality(state.userDataUrl);
        syncRunBtn();
      };
      reader.readAsDataURL(f);
    });

    $("garment-file").addEventListener("change", (e) => {
      const f = e.target.files && e.target.files[0];
      if (!f) return;
      const reader = new FileReader();
      reader.onload = () => {
        state.garmentDataUrl = String(reader.result || "");
        $("garment-file-name").textContent = `Attached: ${f.name}`;
        $("m-thumb").src = state.garmentDataUrl;
        $("m-thumb").classList.remove("hidden");
      };
      reader.readAsDataURL(f);
    });

    // Pointer-driven Before/After slider
    const sliderEl = $("slider-view");
    let dragging = false;
    const moveAt = (x) => {
      const r = sliderEl.getBoundingClientRect();
      setSliderPct(((x - r.left) / r.width) * 100);
    };
    sliderEl.addEventListener("pointerdown", (e) => {
      dragging = true;
      moveAt(e.clientX);
    });
    window.addEventListener("pointermove", (e) => {
      if (dragging) moveAt(e.clientX);
    });
    window.addEventListener("pointerup", () => {
      dragging = false;
    });

    $("v-slider").addEventListener("click", () => {
      $("slider-view").classList.remove("hidden");
      $("side-view").classList.add("hidden");
      $("v-slider").classList.add("active");
      $("v-side").classList.remove("active");
    });
    $("v-side").addEventListener("click", () => {
      $("slider-view").classList.add("hidden");
      $("side-view").classList.remove("hidden");
      $("v-side").classList.add("active");
      $("v-slider").classList.remove("active");
    });

    $("dl-btn").addEventListener("click", () => {
      if (!state.resultUrl) return;
      window.open(state.resultUrl, "_blank", "noopener,noreferrer");
    });

    function emitFeedback(rating, reason) {
      $("fb-chips").classList.add("hidden");
      $("fb-done").classList.remove("hidden");
      window.dispatchEvent(
        new CustomEvent("vton:feedback", {
          detail: {
            sku: state.sku,
            title: state.title,
            size: state.size,
            fitStyle: state.fitStyle,
            rating,
            reason: reason || "",
          },
        })
      );
    }
    $("fb-up").addEventListener("click", () => emitFeedback("up", ""));
    $("fb-down").addEventListener("click", () => $("fb-chips").classList.remove("hidden"));
    root.querySelectorAll(".fb-chip").forEach((c) => {
      c.addEventListener("click", () => emitFeedback("down", c.dataset.r));
    });

    $("add-bag").addEventListener("click", () => {
      window.dispatchEvent(
        new CustomEvent("vton:add-to-cart", {
          detail: {
            sku: state.sku,
            title: state.title,
            size: state.size,
            fitStyle: state.fitStyle,
            price: state.price,
            thumb: state.garmentDataUrl,
          },
        })
      );
      wipeAndClose();
    });

    async function openModal(opts = {}) {
      state.sku = opts.sku || window.__VTON_ACTIVE_SKU__ || DEFAULT_SKU;
      state.title = opts.title || "Virtual Try-On";
      state.price = Number(opts.price) || 0;
      state.size = VALID_SIZES.includes(opts.size) ? opts.size : "M";
      state.garmentDataUrl = "";
      if (opts.garmentImageUrl) {
        try {
          state.garmentDataUrl = await urlToDataUrl(opts.garmentImageUrl);
        } catch {
          state.garmentDataUrl = "";
        }
      }
      $("m-title").textContent = state.title;
      if (state.garmentDataUrl) {
        $("m-thumb").src = state.garmentDataUrl;
        $("m-thumb").classList.remove("hidden");
        $("garment-fallback-wrap").classList.add("hidden");
      } else {
        $("m-thumb").classList.add("hidden");
        $("garment-fallback-wrap").classList.remove("hidden");
        $("garment-file-name").textContent = "Optional in Mock mode";
      }
      $("backdrop").classList.remove("hidden");
      calcEstCm();
      syncStep1();
      setStep(1);
      startTimer();
    }

    window.VTONPlugin = { open: openModal, close: wipeAndClose };

    if (MOUNT_SELECTOR) {
      const mount = document.querySelector(MOUNT_SELECTOR);
      if (mount) {
        const b = document.createElement("button");
        b.type = "button";
        b.textContent = "Try On Virtually";
        b.style.cssText =
          "padding:10px 18px;border:none;border-radius:10px;background:#141517;" +
          "color:#fff;font-weight:700;font-size:13px;cursor:pointer;";
        b.addEventListener("click", () => openModal({ sku: window.__VTON_ACTIVE_SKU__ || DEFAULT_SKU }));
        mount.appendChild(b);
      }
    }

    window.dispatchEvent(new CustomEvent("vton:ready"));
  }

  (async () => {
    const ok = await checkBackendHealthy();
    if (!ok) {
      console.warn("[VTONPlugin] Backend unavailable — failing open (hidden).");
      return;
    }
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", initShadowPlugin, { once: true });
    } else {
      initShadowPlugin();
    }
  })();
})();