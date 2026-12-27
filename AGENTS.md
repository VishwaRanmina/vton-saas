# AGENTS.md — VTON SaaS (D:\vton-saas)

## Project Goal
Multi-tenant Virtual Try-On SaaS plugin for clothing e-commerce (Shopify and any custom/WooCommerce website).
DO NOT rewrite the backend from scratch. Extend the existing architecture cleanly in small, testable PRs.

## Tech Stack & Structure
- `backend/`: Python FastAPI, async SQLAlchemy, PostgreSQL (Supabase), Ruff, Pytest.
  - API: `backend/app/api/tryon.py` (`POST /api/v1/tryon`)
  - Config: `backend/app/core/config.py`
  - Schemas: `backend/app/schemas/tryon.py`
  - Providers: `backend/app/providers/` (`base.py`, `registry.py`, `gemini.py`, `fashn.py`)
  - Services: `backend/app/services/` (`billing.py`, `cache.py`, `concurrency.py`, `quality_gate.py`, `router.py`, `spend_guard.py`, `alerts.py`)
  - Always inspect `backend/app/models.py` (or `backend/app/models/`) and actual SQL schema before assuming model class names or columns.
- `widget/`: Vanilla JS Shadow DOM embed (`vton-plugin.js`) and local product-page demo (`demo.html`).

## Locked Storefront User Flow (Do Not Change Without Asking)
1. Product page injects ONLY a `Try On Now` button directly below the `Add to Cart` button.
2. Garment image is loaded automatically from the product page (never force shoppers to upload the shirt image unless explicitly requested).
3. Modal Step 1 (Fit & Look):
   - Usual clothing size: `XS`, `S`, `M`, `L`, `XL`, `XXL`
   - Dynamic body measurement: `Shoulder Size` for tops, `Hip Size` for bottoms (with `Small`/`Medium`/`Large` presets + `in`/`cm` toggle)
   - Look / Fit Style: `Regular Fit`, `Slim Fit`, `Oversize`
4. Modal Step 2 (Upload Your Image + Notices):
   - Show auto-loaded garment thumbnail + user image upload
   - Must display honest AI disclaimer: "This preview may not be 100% accurate and AI can make mistakes."
   - Must display real auto-delete notice matching `AUTO_DELETE_MINUTES` (default 15 minutes)
5. Step 3/4: Generate finalized look -> Before/After slider & Side-by-Side + Add to Cart trigger.

## Non-Negotiable Architecture & Security Rules
- Multi-tenant isolation: Every DB query for products, variants, cache, credits, logs, and jobs MUST be scoped by verified `store_id`.
- Atomic billing invariant: Preserve `reserve_credit` -> provider execution -> `finalize_success` OR `refund_credit` on failure/timeout. Never double-charge or skip refunds on provider exceptions.
- Idempotency & concurrency: Never weaken `idempotency_key` replay handling or `run_with_store_limit`.
- Cache safety: Cache keys must include `store_id`, `variant_id`, `model_source`, `selected_size`, `garment_category`, `fit_style`, measurement tag, and image hashes.
- Input & SSRF safety: Validate image magic bytes/dimensions/max size (5 MB). If fetching `garment_image_url`, enforce HTTPS-only, block non-global/private IPs, disable redirects, and cap response bytes.
- Frontend XSS safety: Inside `vton-plugin.js`, never inject untrusted server/page strings via `innerHTML`; use `textContent` and DOM APIs. Preserve Shadow DOM isolation and fail-open behavior (hide button silently if backend `/health` fails).
- Privacy: Never persist raw user photos to disk permanently.
- Secrets: Never commit, print, or hardcode `.env` values, API keys, or DB passwords.
- Mock safety: Automated tests must run with `MOCK_AI_MODE=true` and make zero paid external API calls.

## Verification Commands
Run from `backend/` using the active virtual environment (on Windows: `venv\Scripts\activate`):
- Lint: `ruff check app tests`
- Tests: `python -m pytest -v`

## Working Style
- Always start by inspecting the relevant files and reporting a short plan before editing.
- Make minimal, targeted changes. Never delete unrelated code or alter DB migrations destructively.
- Add or update pytest tests for every backend behavior change.
- End every task with: (1) files changed, (2) exact commands run and output summary, (3) manual steps or risks remaining.