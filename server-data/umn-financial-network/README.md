# UMN Financial Network

Original, isolated financial-simulation platform for the UMN private network.

## Status

This directory is the integration foundation, not a claim that the full platform is deployed. Production activation is deliberately gated until the services, persistence, tests, and runtime health checks are complete.

## Target modules

- **Core banking:** customer profiles, virtual accounts, double-entry ledger, balances, statements, internal transfers, limits and audit events.
- **Card issuing:** virtual test cards, lifecycle, token references, card controls and authorization decisions.
- **Payment switch:** acquirer/issuer routing, ISO 8583 message parsing/packing, authorization, financial completion, reversal, refund, timeout and idempotency.
- **ISO 20022:** structured payment/transfer message profiles and validation, kept separate from ISO 8583 card-switch traffic.
- **ATM:** virtual cash dispenser, PIN verification, balance inquiry, withdrawal, deposit, reversal and device/operator console.
- **POS:** merchant terminals, purchase, refund, void, settlement batches and terminal diagnostics.
- **Wallet:** wallet balances, tokenized links to virtual cards, payment confirmation and transaction history.
- **Store:** catalog, cart, checkout, orders, refunds, merchant dashboard and subscription management.
- **Subscription:** UMN Full virtual license priced at 10 RON/month, paid only from simulated UMN balance or virtual test cards.
- **Administration:** roles, permissions, risk rules, audit log, reconciliation, service health and configuration.

## Protocol scope

ISO 8583 is used for card-network transaction messages (for example authorization, financial transaction, reversal and network-management message families). Message profiles, field dictionaries, encodings, MAC/PIN handling and transport framing must be explicit and versioned. No real PAN, PIN, CVV, production cryptographic keys or real card rails are permitted.

ISO 20022 is used for financial-institution payment and account-reporting message flows. It is not a replacement for ISO 8583 in the card switch. Message schemas must be versioned and validated against published message definitions.

Related standards to implement as appropriate to the simulator include ISO 9564 (PIN management), ISO 4909 (magnetic-stripe track data concepts), ISO 7816 (smart-card/APDU test flows), EMVCo contact/chip test data, and ISO 4217 currency codes. Support is simulated and must not be described as certification or production-network connectivity.

## Architecture rules

1. A single authoritative double-entry ledger owns all monetary balances.
2. Every state-changing transaction is atomic, idempotent and auditable.
3. Card, ATM, POS, wallet and store modules call the same internal payment API; none may edit balances directly.
4. Test PANs and credentials are synthetic. Sensitive authentication data is never written to logs.
5. PostgreSQL data lives on a persistent runtime volume, not the ephemeral GitHub Actions runner.
6. Third-party components are vendored only with an explicit compatible license and their notices retained.
7. Deployments use a separate feature branch until automated checks pass; production workflow files are not changed by the foundation commit.

## First integration candidates

See `components.lock.json` and `THIRD_PARTY_NOTICES.md`. These are candidate sources, not yet vendored or running services.

## Deployment domains

The intended internal hostnames are configurable and must be provisioned through the existing UMN gateway. No DNS records or certificates are created by this source-only foundation.

## Release gates

- database migrations and ledger invariants pass;
- ISO 8583 pack/unpack round-trip and authorization/reversal tests pass;
- ISO 20022 schema validation tests pass;
- ATM/POS/wallet/store end-to-end flows pass;
- secrets and test card data are redacted;
- persistent-volume restart/restore test passes;
- runtime health checks pass before enabling public routes.
