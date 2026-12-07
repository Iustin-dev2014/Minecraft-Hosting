# UMN Website Hosting — operational design and release checks

## Network and trust boundary

Tenant websites are direct labels under `.umn.internal` and remain private to Tailscale. They are not added to public DNS. Admin owns a separate `website-sites.json` registry; user-site records are never inserted into the UMN service registry or Minecraft custom-domain registry.

The Admin publisher writes DNS host records only for a published site whose Hosting runner has a fresh, valid Tailscale address. The Hosting runner serves that Host header through its dedicated HTTPS listener on port 443. Admin's certificate issuer verifies the exact dashboard name plus all published tenant names in the CSR SAN set. The UMN Root CA must be trusted by clients.

## Tenant data and serving

- Admin stores hostname ownership, account/instance binding, license binding and publication state in its persistent tenant registry.
- Website HTML, title and configuration are encrypted with AES-256-GCM using the Admin state-encryption root and per-instance/site associated data before they are persisted. The private Admin Vault mirrors the encrypted state; the Owner portal rehydrates its local index from the authenticated Admin state API after a runner restart.
- The Host-header dispatcher resolves only a published, unexpired tenant record through the authenticated private Admin API. The response carries the `umn-user-website` classification header.
- Tenant HTML is allowlist-sanitized. Scripts, forms, embeds, SVG, objects and server-side code are not accepted.
- The renderer applies security headers, HTTPS redirect, optional theme, SEO metadata, contact link, public Minecraft status, maintenance page, custom 404, aggregate analytics, cache policy, gzip and request-rate controls where entitled.
- This is static multi-tenant isolation inside the Hosting application, not OS/container isolation. There is no tenant executable code.

## License lifecycle

Admin issues cryptographically random 25-digit keys, stores only SHA-256 digests, binds them to mailbox/account and optionally instance, sets expiry and activation count, and sends the key through UMN Mail. Trial is one per instance, 14 days, 25 simple features, one site and one activation. Full and Custom use Admin-selected feature IDs, expiry and activation limits.

Redeem is validated by Admin and is idempotent for the same instance while preventing activation on a different instance once the usage limit is reached. The Owner portal's Change product action redeems a replacement key and updates both Admin and Hosting entitlement state.

## Owner flow

1. Choose a direct `label.umn.internal` hostname.
2. Select entitled features from the 25 simple / 25 advanced catalog.
3. Build the page with safe HTML blocks, preview, images, links, downloads and public Minecraft status.
4. Re-authenticate with the Minecraft Hosting Owner password. Admin verifies it without returning the password.
5. Redeem a 25-digit key or request the UMN Mail trial. The trial page shows a plain white Processing screen with animated dots for three seconds, then returns to the wizard with the key activated.

Publishing reserves the hostname in Admin, updates private DNS, renews the Hosting runner certificate with the tenant SAN, and serves the static page over HTTPS. Publishing and deletion both refresh the certificate SAN list; expired licenses are excluded from DNS and certificate host lists. Site deletion releases the DNS reservation. Replacing a license uses Change product.

## Admin dashboard

The Admin dashboard has a Website Licenses page for Trial, Full and Custom generation, recipient mailbox, expiry, activation limit, optional instance binding and custom feature IDs. It lists issued licenses, delivery state, activation count and expiry. License plaintext is delivered by UMN Mail, not displayed in the dashboard.

## Release verification still required

The repository CI checks Python syntax, portal/engine tests and the generated Hosting Flask application's Python source. Admin CI checks Python syntax. After the user manually starts each workflow, verify:
- trial email delivery and redemption;
- Admin generator Full/Custom delivery and Change product;
- DNS resolution from a Tailscale client;
- certificate SAN and direct `https://label.umn.internal` access;
- create, edit, publish, analytics, version restore and delete;
- cross-instance and cross-account access rejection;
- Owner re-authentication and server-control entitlement checks.

Do not describe a workflow as deployed until these live checks pass. Production workflows are not started automatically by code changes.
