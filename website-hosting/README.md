# UMN Website Hosting — isolated runtime foundation

Separate Flask process; static HTML only. No shell execution, Docker socket, Minecraft filesystem, Admin filesystem, or tenant-supplied executable code. Bind to loopback and place behind a separately managed HTTPS reverse proxy. Dashboard cookies must never be scoped to .umn.internal.

The control API uses a dedicated bearer secret. Site creation additionally requires a short-lived Admin-signed HMAC entitlement bound to product, owner instance and exact hostname. Every management lookup is scoped to the authenticated owner. Site IDs are not authorization.

HTML is allowlist-sanitized; scripts, styles, forms, embeds, event handlers, SVG and objects are excluded. A restrictive CSP and security headers are emitted.

Routes:
- GET /health
- POST /control/sites
- GET /control/sites?owner_instance=...
- GET /control/sites/<site_id>?owner_instance=...
- PUT /control/sites/<site_id>
- POST /control/sites/<site_id>/publish
- DELETE /control/sites/<site_id>?owner_instance=...
- GET / for public Host-based site serving

The 25 simple and 25 advanced capabilities are catalogued in engine.py. The engine rejects enabled options without an installed enforcement path; it does not pretend missing integrations are active.

NOT READY FOR PRODUCTION: Admin license issuance, dashboard UI, reverse-proxy routing, DNS reservations, TLS certificate issuance, systemd hardening, backups, and end-to-end tests still need integration.

Security references: OWASP Multi-Tenant Security Cheat Sheet, OWASP Docker Security Cheat Sheet, OWASP TLS Cheat Sheet.
