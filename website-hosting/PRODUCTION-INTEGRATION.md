# UMN Website Hosting — production integration plan

## Addressing and trust zones

Website labels are direct children of the configured UMN domain (for example, shop.umn.internal). The Admin reservation service must own the global namespace and reject collisions with all service labels and existing reservations. A user-site marker is descriptive only; it is not an authorization boundary.

The current UMN deployment resolves .umn.internal privately through Tailscale. The feature must not publish these names to public DNS or imply internet-wide reachability. If public hosting is ever desired, it requires a separately approved public parent domain, public DNS zone, public ingress and abuse controls.

## Five-page owner flow

1. Reserve an available label. Reservation is temporary and server-side; never trust browser availability checks.
2. Configure website options. Render exactly 25 simple and 25 advanced catalog entries from the server's entitlement manifest. Grey out unavailable capabilities. A toggle must only be saved when its enforcement integration is deployed.
3. Build the site using safe blocks (headings, paragraphs, links, images, lists, cards, public Minecraft status). Provide Skip and return-to-editor paths. Never allow arbitrary tenant scripts or server-side code in the shared hosting process.
4. Re-authenticate the Owner password through the existing Hosting auth boundary; do not ask for or transmit the UMN Mail password.
5. Redeem a 25-digit license. The server validates checksum/format, hash lookup, expiry, usage count, installation binding, owner binding, product and entitlement set. Redeem operations must be atomic and idempotent.

## License lifecycle

- Store only a keyed digest of the 25-digit key; show plaintext once to the Admin operator.
- Use cryptographically secure generation and a checksum to detect mistyped keys.
- Trial claim is atomic and one per eligible owner identity. It expires after 14 days and grants a server-defined half-feature entitlement set.
- Full and Custom keys use explicit feature IDs, expiry, usage limit, instance binding, revocation and audit history.
- Email links contain a high-entropy, short-lived, single-use claim token. The 3-second Processing page is presentation only; the server controls issuance, delivery and redemption.
- Mail delivery failure must not silently consume a trial or expose a plaintext key in logs.

## Isolation and edge

- The engine runs as a dedicated OS identity in its own service/container, with read-only code, writable tenant-only data, no capabilities, no host mounts, no Docker socket and no access to the Minecraft world or Admin secrets.
- The reverse proxy is the only public/private listener for website traffic. It validates Host against Admin reservations and terminates HTTPS with a per-host certificate. Do not reuse the Admin or Auth certificate private keys.
- Dashboard cookies remain host-only for dashboard.umn.internal; never set Domain=.umn.internal.
- Each site has separate data quota, request budget, upload quota, access log scope and backup/restore scope.
- Website-to-Minecraft actions are not direct process commands. They use narrowly scoped, signed, expiring Admin capabilities with per-site rate limits, confirmation policy and audit events.
- Public status data is a curated allowlist. Never expose player IPs, UUIDs, console output, filesystem paths, secrets, or private network details.

## Release gates

Do not merge or deploy until all are true:
- Admin license API + generator UI and mail claim flow are implemented.
- Hosting five-step wizard, editor, save/publish/delete UI and Owner re-auth are implemented.
- DNS reservation, collision tests, host routing and TLS issuance are integrated.
- Dedicated runtime service, OS sandbox, resource quotas and firewall rules are installed.
- Cross-tenant, IDOR, host-header, XSS, upload, license replay, trial replay, quota and backup-restore tests pass.
- Existing Minecraft Hosting, UMN Mail, Owner 2FA, Admin, Auth and private HTTPS smoke tests pass.
- main and umn-runtime contain matching approved changes before production rollout.
