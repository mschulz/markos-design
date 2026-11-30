# M2-E production mail plan

Status: approved on 2026-11-29, with the open questions answered as proposed. Nothing is provisioned. Mail stays off until the owner turns it on in the last step.

This plan takes the Gmail code from M2-A to M2-E3 into the M7 production profile. It maps each item of the [M2-E gate checklist](m2-gmail.md#m2-e-gate-checklist) to production, and lists the code, runbook and owner decisions still needed.

## Starting point

- **Mail code.** Sync, OAuth connect, the push endpoint and bill import from a label are merged (M2-A to M2-E3). The fixture process runs them against a fixture Google.
- **Profile.** `ProductionServiceConfig` (`control_lifecycle/production.py`) already has the mail settings: `mail_enabled`, `mail_worker_public_key`, `push_account`, `pubsub_topic` and the Google client ID. Its checks allow mail settings only on the gateway and the mail process.
- **Services.** `control_lifecycle/service.py` starts the real Google clients when `mail_enabled` is set. The gateway seals tokens with the worker's public key. The mail process opens them with `mail-token-key`. Both write bill originals to the Spaces bucket.
- **Provisioning.** `provision.py` creates the `markos_mail` database login and a `mail-token-key`. It writes no mail configs.
- **Compose.** `compose.production.yml` has no mail service. Caddy forwards every path to the gateway, so `/api/v1/mail/callback` and `/api/v1/mail/alerts` need no Caddy change.
- **CI.** The production boot test runs with mail off.

## Decisions

1. **Separate Google Cloud project for mail.** Owner decision, 2026-11-29. Sign-in keeps its M7 project. The mail project is created while signed in as the mailbox's own Google account, with only the Gmail API, Pub/Sub and the IAM API turned on. Google did not offer Personal mode, so the app is External and published unverified ([Gmail plan](m2-gmail.md), decision 9). This keeps the restricted `gmail.readonly` scope away from sign-in.
2. **Two OAuth clients, two secrets.** The issuer keeps `google-client-secret` from the sign-in project. The gateway and the mail process get a new secret file, `mail-google-client-secret`, mounted under the same target name, `MARKOS_CONTROL_GOOGLE_CLIENT_SECRET`. Each container sees only the secret it uses. Their `google_client_id` is the mail project's client.
3. **Label.** `Financial/Riverhills/Electricity`, as decided on 2026-11-27 (gate item 10).
4. **Retention.** As decided on 2026-11-27 (gate item 2): email stays in Gmail, bill originals stay in MarkOS.

## Gate items in production

| Gate item | Production answer | Where |
|---|---|---|
| 1. Host | The M7 Droplet. `<host>` is `https://markos.mcguyver.com`, with a Let's Encrypt certificate from Caddy. The gateway and the mail process run in the same Compose project. | Done (M7) |
| 2. Retention | Decided. | Done |
| 3. Project | New project, External app published unverified, Gmail API, Pub/Sub and IAM API only (decision 1). | M2-E6 runbook |
| 4. OAuth client | Web client in the mail project. Redirect URI `<host>/api/v1/mail/callback`. Scope `gmail.readonly` only. | M2-E6 runbook |
| 5. Topic | One topic in the mail project. Publisher role for `gmail-api-push@system.gserviceaccount.com` on that topic only. | M2-E6 runbook |
| 6. Push subscription | Endpoint `<host>/api/v1/mail/alerts`, OIDC, a dedicated service account with no other roles. Deadline 10 seconds, retention 7 days, expiry never. The gateway's `push_account` is that service account. The audience is the endpoint URL. | M2-E6 runbook, M2-E5 config |
| 7. Dead-letter topic | 5 delivery attempts. See open question 1. | M2-E6 runbook |
| 8. Secrets | Root-only files in `/etc/markos/secrets`, mounted by Compose, as in M7 (decision 2). The mail worker's private key is `mail-token-key`. The gateway gets only the public key, in its config. | M2-E5 |
| 9. Code | M2-E5 below. | M2-E5 |
| 10. First connect | Gmail filters first, then connect from the Mail page. Check the two Gmail details listed in the gate. | M2-E6 runbook |

## Delivery

Each step is one PR, reviewed and merged separately. Tests never call Google.

1. **M2-E4 plan:** this document.
2. **M2-E5 code.** Mail stays off by default. Done as follows:
   - **Compose:** `compose.production.yml` stays mail-off. A separate file, `compose.production-mail.yml`, adds the `mail` service and the gateway's mail secrets. The mail service gets its database DSN, `mail-token-key`, `mail-google-client-secret` and the Spaces keys. The gateway also gets the mail database DSN and `mail-google-client-secret`. The old `mail` profile in the base file is removed: it mounted the sign-in secret and the wrong DSN name.
   - **Provisioning:** `site.json` takes an optional `mail` section (`enabled`, client ID, topic, push account). `enabled` defaults to false. When it is true, `configs` writes `mail.json` and a gateway config with mail on, with the public key from `mail-token-key`. `database` adds the `control-mail` service identity, as the fixture process does (publish and ingest mail). With no section, the configs stay as today.
   - **Configs are rewritten when they change.** They hold no secret and come from `site.json` alone, so `configs` replaces a changed file atomically. Secrets are still never overwritten.
   - **CI:** the production boot job runs twice, with mail off and with mail on. The mail-on run checks that every service is healthy, that the Mail routes answer 401 without a session or push token, and that only the mail process holds `mail-token-key`. A unit test checks that the mail pass makes no Google client while no mailbox is due.
3. **M2-E6 runbook:** [m2-e-mail-runbook.md](m2-e-mail-runbook.md). Steps for the mail project, OAuth client, topic, push subscription, dead-letter topic and secrets. Then `provision.sh` with mail on, the Gmail filters and the first connect, with the checks from gate item 10.

## Rule change

`CLAUDE.md` says Gmail stays off until the owner enables it. The owner enables it by approving the gate checklist and running the last M2-E6 step. `CLAUDE.md` and `docs/decisions.md` change in that PR to say a real mailbox is connected in production. Agents, models, sending and changing mail stay off.

## Open questions

1. **Dead-letter subscription.** A topic with no subscription drops its messages. Proposed: one pull subscription on the dead-letter topic, with 7-day retention, that the owner checks in the Google console. No MarkOS code reads it. A dropped alert loses no mail, because the next sync reads by history ID.
2. **Pub/Sub cost.** One mailbox sends few alerts, so the cost is expected to be near zero. The current free tier is not checked yet.
3. **Failure alerts.** Mail failures reach the logs only, as chat and store failures do. A notification to the owner is not in this plan.
