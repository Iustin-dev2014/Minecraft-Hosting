# UMN Owner Features

## Private Minecraft domain

The Owner Dashboard includes a **Choose a domain** page. The Owner selects one label and submits it to the central Admin service. Admin validates the registered instance and owner, enforces global uniqueness, signs the assignment with the UMN RSA key, and publishes the name into the private CoreDNS zone.

Names use the form:

    <label>.mc.umn.internal

The name resolves to the instance's Tailscale IPv4 address. It is not a public Internet domain. Devices need access to the UMN DNS zone; external Tailscale device-share recipients may need to use the shared node's MagicDNS FQDN or private IP unless they configure a resolver for the UMN zone.

Game traffic no longer uses Bore or a public game relay. Java Edition uses TCP 25565 over Tailscale. Bedrock uses TCP and UDP 19132 over Tailscale.

## Official Bedrock Dedicated Server

The setup wizard offers **Bedrock Dedicated Server (Official Mojang)**. The installer asks Mojang's official download metadata service for the stable Linux package, validates that the URL is on minecraft.net, and downloads the ZIP directly from Mojang. It does not use community mirrors.

The installer configures:

- Native Linux executable (no Java runtime)
- server-port=19132
- server-portv6=19133
- transport=nethernet

The server is launched with its package directory in LD_LIBRARY_PATH. UMN requires a stable BDS release at least 1.26.60 for the October 2026 NetherNet networking change.

Official download page: https://www.minecraft.net/en-us/download/server/bedrock

## Internal UMN Mail

The Owner Dashboard currently shows the Mail area as preparation-only. It does not create mailboxes or issue credentials yet.

The Admin Node is a temporary GitHub-hosted runner, so its local disk cannot be the only persistent mail store. Mailbox creation must wait until a durable PostgreSQL service or dedicated persistent mail host is provisioned. The planned mail engine is Stalwart, with IMAP and authenticated SMTP available only over Tailscale. No public SMTP relay or external mail delivery is part of the internal-only design.
