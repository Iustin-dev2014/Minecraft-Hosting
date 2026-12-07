# UMN Website Hosting

UMN Website Hosting is integrated into the Minecraft Hosting Owner Flask application through `website-hosting/portal.py`. The Owner portal is available at `/website`.

## Current architecture

- Owner-only five-step wizard, feature catalog (25 simple + 25 advanced), HTML editor, preview, image/link/download helpers and public Minecraft status block.
- Owner password re-authentication is verified by Admin without returning or revealing the password.
- Admin is authoritative for 25-digit license issuance, 14-day trial, mailbox verification, email delivery, activation limits, expiry, instance/account binding and feature claims.
- Admin stores a separate tenant website registry. User hostnames are direct children of `umn.internal`, reserved outside the UMN service registry and marked `umn-user-website`.
- Publishing writes private Tailscale DNS host records to the Hosting runner. The Hosting app serves the matching site by Host header over a dedicated HTTPS listener on port 443, using a Root CA certificate whose SAN set includes the published tenant names.
- Tenant HTML is allowlist-sanitized. Scripts, event handlers, forms, embeds, SVG, objects and arbitrary server-side code are not permitted. Each site is a static tenant document, not a separate container or process.
- Site content and SQLite metadata are stored under `server-data/website-hosting` and use the Hosting repository's existing state-persistence workflow. Admin license and hostname registries use Admin's persistent data/vault mechanism.
- The public Minecraft widget exposes only version, online/offline state and aggregate player counts.

## Key routes

Owner portal:
- `GET /website`
- `GET /api/website/catalog`
- `GET/POST /api/website/sites`
- `GET/PUT/DELETE /api/website/sites/<site_id>`
- `POST /api/website/sites/<site_id>/publish`
- `POST /api/website/sites/<site_id>/change-product`
- `GET /api/website/sites/<site_id>/analytics`
- `GET /api/website/sites/<site_id>/versions`
- `POST /api/website/sites/<site_id>/versions/<version>/restore`
- `GET /api/website/sites/<site_id>/audit`

Admin:
- `POST /api/v1/websites/<instance_id>/trial`
- `POST /api/v1/websites/<instance_id>/redeem`
- `POST /api/v1/websites/<instance_id>/register`
- `POST /api/v1/websites/<instance_id>/sites/<site_id>/publish`
- `POST /dashboard/websites/licenses`
- `GET /dashboard/websites/licenses`

## Entitlements

- Trial: 14 days, exactly the 25 simple feature IDs, one site and one instance activation.
- Full: 25 simple + 25 advanced feature IDs, standard site quota and configurable activation limit.
- Custom: Admin-selected feature IDs, expiry, activation limit and optional instance binding.
- A replacement license is activated using **Change product**.

## Security and scope

- `.umn.internal` websites are private to the UMN/Tailscale network; they are not published to public DNS.
- Admin owns the global hostname namespace and license authority.
- Hostname routing and certificate SANs are derived from Admin's tenant registry.
- Website HTML is static and sanitized; tenant code is never executed.
- Owner server controls are Owner-authenticated Hosting actions, not unauthenticated public visitor controls.

## Validation

- `.github/workflows/website-engine-ci.yml` compiles the portal and engine, runs portal/engine tests, and compiles the generated Hosting Flask application extracted from the workflow.
- Admin's `.github/workflows/website-hosting-admin-ci.yml` compiles `server/umn_api.py`.
- CI validation does not replace a production smoke test after the user manually starts the Hosting and Admin workflows.

## Implementation boundary

The feature catalog includes the requested 50 IDs, but not every advanced integration is currently an executable runtime capability. Forms, arbitrary embeds/scripts, password-protected pages, arbitrary custom domains, scheduled publishing and outbound webhooks are intentionally not exposed as executable tenant code. The current service is static/private website hosting, not a general-purpose public PHP/Node hosting platform.
