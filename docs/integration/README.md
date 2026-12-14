# SAP & Ariba Integration Architecture (Contract-First)

## Topology: Group Integration Middleware Only
All traffic between ERP/Procurement systems (**SAP S/4HANA**, **SAP Ariba SLP/Buying**) and the Sanctions Screening Service flows exclusively through the **Group Integration Middleware** (e.g. SAP Integration Suite / Azure Integration Services / API Management). **Point-to-point connections are prohibited.**

```
+-------------------+        +-------------------------------+        +----------------------------+
|   SAP S/4HANA     | -----> |                               | -----> | Screening Service API      |
| (Business Partner |        |  Group Integration Middleware |        | POST /api/v1/integration/  |
|  & Payment Run)   | <----- |  - OAuth2 / OIDC M2M auth     | <----- |      vendor-events         |
+-------------------+        |  - Schema mediation           |        | GET  .../vendors/{id}/     |
                             |  - Idempotency-Key routing    |        |      status                |
+-------------------+        |  - Retry & Dead-Letter Queue  |        | POST .../payment-release   |
|    SAP Ariba      | -----> |  - Daily reconciliation       |        +----------------------------+
| (Supplier Lifecycle        |                               |
|  & Onboarding)    | <----- +-------------------------------+
+-------------------+
```

## Contracts
1. [`inbound_vendor_events.yaml`](./inbound_vendor_events.yaml): Inbound vendor/business-partner lifecycle events (`vendor.created`, `vendor.name_changed`, `vendor.address_changed`, `vendor.bank_changed`, `vendor.ownership_changed`).
2. [`outbound_screening_status.yaml`](./outbound_screening_status.yaml): Outbound vendor screening status pushed via the middleware and queryable per vendor.
3. [`payment_release_check.yaml`](./payment_release_check.yaml): Synchronous pre-payment / PO-release gate returning `cleared`, `pending`, or `blocked` with case reference.

## Reliability Controls
- **Idempotency:** Every inbound event requires an `idempotency_key`. Replays with matching payload return the stored outcome (`idempotent_replay: true`) without duplicate screening or duplicate cases.
- **Retries & Dead-Letter Queue (DLQ):** Outbound middleware dispatch retries transient 5xx/network failures with backoff and routes exhausted deliveries to `integration_dlq` for compliance/operations replay.
- **Fail-Safe Default:** Unscreened vendors in payment-release checks default to `pending` (`never auto-cleared`).
- **Reconciliation:** Daily summary report reconciles inbound events, outbound deliveries, DLQ backlog, and per-vendor statuses.
- **Zero Production Credentials:** No real SAP, Ariba, or middleware endpoints are configured here; all adapters target local mocks only until Group IT supplies tenant endpoints and M2M client credentials.
