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

The Owner Dashboard Mail area now has mailbox status, mailbox creation and credential recovery for the authenticated UMN Owner. The Admin API independently checks the registered UMN instance and its Tailscale source identity before provisioning the account in Stalwart. Each Owner receives one address in the `@mail.umn.internal` domain. The generated mailbox password is shown after creation and can be recovered through the Owner-only dashboard route; it is encrypted in the central Admin registry and mirrored to private Admin Vault; it is never stored there in plaintext.

The Admin workflow installs Stalwart and connects it to a loopback-only PostgreSQL database. The default blob and search stores use PostgreSQL as well, so messages, attachments, account data and search metadata are covered by the encrypted database snapshots. Snapshots include Stalwart's external configuration and the private UMN CA key/certificate, are AES-256-GCM encrypted, RSA-OAEP key-wrapped and RSA-PSS signed, and are published immediately after startup plus every 60 seconds.

Mail clients use `mail.umn.internal`, IMAP over SSL/TLS on TCP 993 and SMTP submission over SSL/TLS on TCP 465. The hostname resolves only in the private UMN DNS zone. The dashboard provides the UMN CA certificate, which must be trusted by each device/mail client. Client compatibility with a user-installed private CA depends on the mail app and device.

UMN Mail is private-only: devices must be connected to Tailscale; inbound SMTP/25 and outbound public SMTP relay are blocked. Mail is exchanged only within `@mail.umn.internal`. There is no public MX service or external mail delivery.

Git backup payloads are capped at 90 MiB to stay below GitHub's 100 MB single-object limit. If the mail database exceeds that size, move the backup payload to durable object storage rather than increasing Git repository size.
