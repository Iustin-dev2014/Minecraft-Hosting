# Deployment

1. Copy `.env.example` to `.env` and replace the example value with a long random secret. Do not commit `.env`.
2. Run `docker compose --env-file .env -f compose.yml up -d --build`.
3. Verify locally with `curl http://127.0.0.1:8787/health`.
4. Open `http://127.0.0.1:8787/` from the host or publish it only behind the UMN HTTPS reverse proxy.
5. Keep the named Docker volume `umn-finance-data`; it stores the SQLite database across container restarts. Back it up while the service is stopped or using a SQLite-consistent backup.

The container runs as an unprivileged user, drops Linux capabilities, uses a read-only root filesystem, and binds its published port to loopback. Configure TLS and access restrictions at the reverse proxy. Do not expose port 8787 directly to the public internet.

This remains a synthetic simulator. API-key authentication is a shared operator key, not individual customer identity or role-based access control. Do not connect real bank accounts, real card networks, or real funds.
