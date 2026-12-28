# Shopify storefront integration

This folder wraps the existing FastAPI try-on backend. The theme app block renders one button mount; `widget/vton-plugin.js` owns the modal and request flow.

## Setup checklist

- Configure Shopify app proxy to forward to `/api/v1/shopify/proxy/config` and set `SHOPIFY_API_SECRET` in the backend environment. Do not put the secret in theme settings.
- Add each connected `*.myshopify.com` domain to the matching store's `allowed_domains` so the verified shop resolves to the correct tenant.
- Set the block's widget script URL, API base URL, and public publishable store key. Publish the widget asset over HTTPS.
- Add the backend origin to the app's `allowed_sources` network access configuration and set the backend's `CORS_ALLOWED_ORIGINS` to the storefront origins that should call it.
- Subscribe to `customers/data_request`, `customers/redact`, and `shop/redact` using the webhook routes in `backend/app/api/shopify.py`.
- Use expiring OAuth tokens for Admin API access; keep OAuth and Shopify API secrets server-side.
- Install the extension in a Partner dev store, place the block directly beneath the buy-buttons block, and test active variants, top/bottom category detection, origin checks, and the app-proxy signature.
- Schedule `cd backend && python -m scripts.cleanup_expired` every five minutes in production.

The app proxy implementation verifies the Shopify signature and timestamp before resolving the shop to a store. It never accepts a client-provided `store_id`.
