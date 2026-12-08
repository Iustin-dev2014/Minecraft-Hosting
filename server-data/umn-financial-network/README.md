# UMN Financial Network (simulation only)

A self-contained, local-first financial sandbox for UMN. It uses synthetic accounts and a SQLite double-entry ledger. It is not a bank, card issuer, payment processor, ATM switch, or production financial system. Never enter real card or bank data.

## Run
```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
UMN_FINANCE_API_KEY=dev-only-change-me python app.py
```
The service listens on `127.0.0.1:8787`. Set `UMN_FINANCE_DB` to a persistent writable path and a strong `UMN_FINANCE_API_KEY` before exposing it beyond localhost. The first run creates the schema.

## API
- `GET /health` (public)
- `POST /v1/accounts` {owner, opening_balance_minor?}
- `GET /v1/accounts/{id}`
- `POST /v1/transfers` {from_account,to_account,amount_minor,reference?}
- `POST /v1/atm/withdraw` {account_id,amount_minor,terminal_id}
- `POST /v1/pos/purchase` {account_id,merchant_id,amount_minor}
- `POST /v1/pos/refund` {transaction_id}
- `GET /v1/transactions/{account_id}`
- `POST /v1/iso20022/pain001` {debtor,creditor,amount_minor,reference}
- `POST /v1/iso8583/pack` {mti,fields} — small educational ASCII field packager, not a certified network profile.

All money is integer minor units (1 RON = 100). All write endpoints require `Authorization: Bearer <UMN_FINANCE_API_KEY>`. Transfers and purchases are atomic and use balanced ledger entries. This starter is deliberately limited: no real PAN/PIN/CVV, external rails, EMV, settlement, KYC, or production-grade ISO certification.
