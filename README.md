# pyreadyhome

Python client and CLI replicating the WWZ **readyhome+** Android app (`com.hastobe.wwzenergieag` v3.5.0) for checking charger/session status and starting or stopping charging sessions on a known charger.

## Installation

```bash
pip install -e .
```

Requires Python 3.10+ and `requests`.

## Python Usage

```python
from pyreadyhome import ReadyHomeClient

with ReadyHomeClient() as client:
    # 1. Authenticate (uses the app's static init token for initSession)
    client.login("you@example.com", "your-password")

    # 2. Check status of a known charger by EVSE-ID (or scanned QR code URL)
    status = client.get_charger_status(evse_id="CH*WWZ*E123456")
    print(status.connector_status, status.is_charging, status.energy_consumption)

    # 3. Start charging (auto-selects your first active non-preauth card tagId)
    session = client.start_charging(evse_id="CH*WWZ*E123456")
    print("Started ChargeLog ID:", session.id)

    # 4. Stop charging (uses ChargeLog ID as remoteStop $transactionID)
    stop_results = client.stop_charger(evse_id="CH*WWZ*E123456")
    print(stop_results)
```

## CLI Usage

Credentials can be passed via `--username`/`--password` or `READYHOME_USERNAME`/`READYHOME_PASSWORD`, and tokens can be persisted (mode `0600`) with `--token-file`:

```bash
readyhome --username you@example.com --password secret --token-file ~/.readyhome_tokens.json status --evse-id CH*WWZ*E123456
readyhome --token-file ~/.readyhome_tokens.json sessions
readyhome --token-file ~/.readyhome_tokens.json cards --evse-id CH*WWZ*E123456
readyhome --token-file ~/.readyhome_tokens.json start --evse-id CH*WWZ*E123456
readyhome --token-file ~/.readyhome_tokens.json stop --evse-id CH*WWZ*E123456
```

## Protocol Notes (Extracted from `readyhome+_3.5.0_APKPure.xapk`)

- **GraphQL endpoint:** `https://wwz.v2.api.htb.services/graphql/`
- **Auth flow:** `initSession` requires the static app init JWT in `Authorization: Bearer <token>`. Subsequent calls use `sessionToken`. On HTTP `401`, `renewSession` is called with `Authorization: Bearer <refreshToken>`.
- **QR / EVSE-ID parsing:** `extract_evse_id()` uses the same regex patterns as `RegexUtils.EVSEID_REGEX` in the app.
- **Start flow:** `attemptStartCharging` -> poll `attemptStartChargingStatus` until `status == "charge_log_attached"` -> poll `chargeLogByID` until `status == "started"`.
- **Stop flow:** `stopCharging` expects `BaseChargeLog.id` (NOT `sessionId`) as `$transactionID`.
