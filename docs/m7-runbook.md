# M7 provisioning runbook

Status: first run 2026-11-29. Steps 8.1, 8.2, 8.3 and 8.5 passed. Step 8.4 is not
confirmed yet. Mark runs each step by hand, in order.
The design is in [m7-production.md](m7-production.md).

This runbook creates real accounts and costs money. It needs no code change.
Mail, Gmail and tools stay off after it.

## Choices

Owner decisions, 2026-11-27:

| Item | Choice |
|---|---|
| Domain | `markos.mcguyver.com` (2026-11-28). It is written `<domain>` below. DNS is at GoDaddy. Leave the `mcguyver.com` records unchanged. |
| Region | DigitalOcean `syd1`. Supabase `ap-southeast-2` (Sydney). |
| VM | 2 vCPU / 4 GiB, Ubuntu 24.04. The Compose limits total about 2.5 GiB. |
| Database | Supabase Pro. It does not pause when idle and has daily backups. Project `markos` in the existing **Alphabet Services** organization, Micro compute, Data API off (2026-11-28). That organization has other members, including its Owner, who can open the database; the owner accepted this. |

## Rules for every step

1. **Never paste a secret into a command, a chat, an issue or the repository.** The
   provisioning script reads each secret at a hidden prompt.
2. **Run commands on the VM from the repository root,** as your own user with `sudo`.
3. **Stop at the first failure.** Each provisioning step is safe to rerun. None of
   them overwrites or rotates a secret.

## 1. Google sign-in client

1. In Google Cloud, create a project (done 2026-11-28: `markos-516100`). Open
   `https://console.cloud.google.com/auth/overview?project=<project-id>`. Use the
   project ID, not the name: another account owns the ID `markos`.
2. Click **Get started**. Set the app name `MarkOS` and your email address. Choose
   **External**.
3. Under **Audience**, leave the status at **Testing**. Your own address is the only
   test user, so only you can sign in.
4. Under **Clients**, create a **Web application** client with the redirect URI
   `https://<domain>/auth/google/callback`.
5. Record the client ID. Keep the client secret for step 6.
6. Find your Google subject ID (`sub`). In the
   [OAuth 2.0 Playground](https://developers.google.com/oauthplayground), authorize
   the scopes `openid email`. Exchange the code, then send a request to
   `https://openidconnect.googleapis.com/v1/userinfo`. The response shows `sub`. Your
   email address is not used. Only `sub` maps to MarkOS.

## 2. Supabase

1. Create a Pro project in `ap-southeast-2`. Use a long generated database password.
2. Record the direct database host: `db.<project-ref>.supabase.co`.
3. Download the database CA certificate. In the dashboard, open
   **Database settings → SSL configuration**.
4. Turn on SSL enforcement, so the database refuses connections without TLS.
5. Network: the direct host is IPv6 only. Buy the **IPv4 add-on**. Step 6.6 tests
   the connection.
6. Spend cap: the IPv4 add-on and Micro compute cost more than Pro includes. While
   the spend cap is on, the dashboard shows **Exceeding usage limits**. Only the
   organization Owner can turn the spend cap off.

## 3. DigitalOcean

1. **Spaces:** create a private bucket in `syd1`. Turn off the CDN and file listing.
2. **Spaces key:** create a **Limited access** key for that bucket, with
   **Read/Write/Delete**. A read-only key lets bills load, but **Save bill** fails
   with "The service is unavailable". The gateway log then shows
   `"event": "store_failed", "action": "save", "step": "write", "status": 403`
   (`$C logs gateway | grep store_failed`). Copy the ID and the secret before you leave the
   page: the secret is shown only once. Keep the key pair for step 6.
3. **VM:** create a Droplet in `syd1`: Ubuntu 24.04, 2 vCPU / 4 GiB, with your SSH key.
   Turn on monitoring.
4. **Firewall:** create a cloud firewall for the Droplet. Allow inbound TCP 22 from
   your own IP address only. Allow TCP 80 and 443 from anywhere. Allow all outbound.
5. **DNS:** point an `A` record for `<domain>` at the Droplet's IP address. Caddy
   needs it before step 7, to get its certificate.

## 4. VM software

1. Install Docker Engine and the Compose plugin from
   [Docker's Ubuntu guide](https://docs.docker.com/engine/install/ubuntu/).
2. Make Docker start at boot:

   ```console
   sudo systemctl enable --now docker
   ```

3. Clone the repository over HTTPS into `/opt/markos`, and check out `main`. The
   repository is public, so it needs no deploy key.
4. Build the runtime image. Its tag is the commit, so the running image is traceable:

   ```console
   export MARKOS_IMAGE_TAG=$(git rev-parse --short HEAD) MARKOS_DOMAIN=<domain>
   C="docker compose -f infrastructure/compose.production.yml"
   sudo -E $C build gateway
   ```

   Set `MARKOS_IMAGE_TAG`, `MARKOS_DOMAIN` and `C` again in every new shell.
   After mail is on, `C` also needs the mail Compose file: see
   [mail runbook step 6](m2-e-mail-runbook.md#6-start-with-mail-on).

## 5. Site file

1. Create the folder and copy the example:

   ```console
   sudo install -d -m 0755 /etc/markos
   sudo install -m 0644 infrastructure/site.example.json /etc/markos/site.json
   ```

2. Make a new owner ID:

   ```console
   cat /proc/sys/kernel/random/uuid
   ```

3. Edit `/etc/markos/site.json` with `sudo nano`. Replace every placeholder: the domain,
   the owner ID, the Supabase host, the Google client ID and subject, and the bucket.
   The file holds no secrets.

## 6. Secrets, configs and database

The script is `infrastructure/provision.sh`. It runs inside the runtime image and
writes to `/etc/markos`. It prints names, never values.

1. Make the private CA and the server certificate, then every generated secret:

   ```console
   sudo -E infrastructure/provision.sh tls
   sudo -E infrastructure/provision.sh secrets
   ```

2. Store the secrets you collected. Each command asks for one value at a hidden prompt:

   ```console
   sudo -E infrastructure/provision.sh put-secret google-client-secret
   sudo -E infrastructure/provision.sh put-secret spaces-access-key
   sudo -E infrastructure/provision.sh put-secret spaces-secret-key
   ```

   `put-secret` never overwrites. To replace a secret later, delete its file in
   `/etc/markos/secrets/` first. Then recreate the services that read it, for
   example `sudo -E $C up -d --force-recreate --wait gateway`. A plain `restart`
   keeps the old value.

3. Copy the Supabase CA from step 2.3 to the VM, then install it:

   ```console
   sudo install -m 0644 <downloaded-ca-file> /etc/markos/tls/supabase-ca.pem
   ```

4. Store the Supabase administrator connection. At the prompt, type it as one line,
   with your host and password. Put `sslrootcert` first, and add no line break:

   `sslrootcert=/etc/markos/tls/supabase-ca.pem sslmode=verify-full host=db.<ref>.supabase.co port=5432 dbname=postgres user=postgres password=<pw>`

   ```console
   sudo -E infrastructure/provision.sh put-secret supabase-admin-dsn
   ```

5. Write the service configs and the broker definitions:

   ```console
   sudo -E infrastructure/provision.sh configs
   sudo -E infrastructure/provision.sh definitions
   ```

6. Set up the database. This creates the groups and one login per service, applies
   the migrations as `markos_migrator` and adds your owner record:

   ```console
   sudo -E infrastructure/provision.sh database
   ```

7. Delete the administrator connection. No service uses it:

   ```console
   sudo rm /etc/markos/secrets/supabase-admin-dsn
   ```

## 7. Start

```console
sudo -E $C up -d --wait
sudo -E $C ps
```

Every service must show `healthy`. Caddy gets its certificate on the first request.

## 8. Smoke test

1. Open `https://<domain>/app`. Sign in with Google. You reach the app.
2. Chat needs an enabled agent and a configuration first:
   1. Open **Agents and health**. Register the test agent if the page asks.
   2. Type a reason under **Reason for state change**, then **Review enable** and
      confirm.
   3. Open **Configuration**. Type a reason under **Reason for configuration
      revision**, at the bottom, not under **Reason for access**. Click **Review
      configuration** and confirm.
   4. Start a conversation and send a message. Click **Refresh messages**. You get a
      fixed test reply. A message runs only while the session that sent it is
      valid. An old queued message ends as `failed / authority`, so send a new one.
3. Open **Electricity bills**. Click **Try sample bill**, then **Save bill**. Never
   use a real bill. Bill answers match fixed phrasings, so use the suggested
   questions: **How much do I owe?** returns 148.50 AUD with its source line.
4. In the DigitalOcean console, check that one object appeared in the bucket.
5. On your Mac, in this repo, sign in with the CLI. The session folder must be
   private (mode 700). zsh does not split a command stored in a variable, so use a
   function:

   ```console
   mkdir -m 700 -p ~/.markos && export O=https://<domain>
   m() { uv run markos-control --production --origin $O --session-file ~/.markos/s.json "$@"; }
   m login --open-browser
   ```

   Sign in with Google, then paste the one-use code the page shows. Then `m me`
   shows your account and owner ID. `m bills` needs the workspace named, and lists
   the test bill:

   ```console
   m bills --owner-id <owner-id> --domain personal
   ```

Stop here if a step fails. Record the result in the PR that closes M7-E.

## 9. Recovery copy

Keep an encrypted copy of the secrets in your password manager (owner decision 4):

```console
sudo tar -C /etc/markos -czf - site.json tls secrets | gpg -c > ~/markos-recovery.tgz.gpg
```

Attach `markos-recovery.tgz.gpg` to a password manager entry, store the passphrase
there too, then delete the local file.

## 10. Restore the database

Supabase Pro keeps 7 daily backups. Deleted rows leave Supabase's backups when the
last backup that holds them expires, after at most 7 days. An erased bill original
is gone for good: MarkOS erases it from the backup bucket too (step 12).

Each deletion also writes a small tombstone file to Spaces, under
`bills-tombstones/`. After a restore, replay those files, so that deletions made
after the backup stay deleted:

1. Stop MarkOS:

   ```console
   sudo -E $C stop
   ```

2. In the Supabase dashboard, open **Database > Backups** and restore the backup you need.
3. Reapply the tombstones. It erases the listed originals from both buckets, and
   prints how many it applied:

   ```console
   sudo -E infrastructure/provision.sh reapply-tombstones
   ```

4. Start MarkOS again, as in step 7.

Data written after the backup is lost. This step only makes sure that deleted
bills and mail records stay deleted.

## 11. Update to a release with a new migration

The gateway and the issuer check that the database has every migration of their
image. Apply the migration before you restart them:

1. Pull and build, as in step 4.4:

   ```console
   git pull && export MARKOS_IMAGE_TAG=$(git rev-parse --short HEAD)
   sudo -E $C build gateway
   ```

2. Store the Supabase administrator connection again, as in step 6.4.
3. Apply the migrations. This is safe to rerun:

   ```console
   sudo -E infrastructure/provision.sh database
   ```

4. Delete the administrator connection, as in step 6.7.
5. Start the new release, as in step 7.

## 12. Bill backup bucket

A second bucket in `sgp1` keeps a copy of every bill original. MarkOS saves each new
original to both buckets, and erases a deleted bill from both. A save fails when
either bucket refuses it. Bills open from the `syd1` bucket only.

### Turn it on

1. In DigitalOcean, create a private bucket in `sgp1`. Turn off the CDN and file
   listing.
2. Give the existing Spaces key **Read/Write/Delete** access to the new bucket too.
   MarkOS uses one key for both buckets. If the console can't change the key's
   buckets, create a new **Limited access** key for both buckets. Then delete
   `/etc/markos/secrets/spaces-access-key` and `spaces-secret-key`, and store the
   new pair as in step 6.
3. Add a `backup` entry to `"spaces"` in `/etc/markos/site.json`:

   ```json
   "backup": {
     "endpoint": "https://sgp1.digitaloceanspaces.com",
     "region": "sgp1",
     "bucket": "<backup-bucket>"
   }
   ```

4. Write the configs, then restart the services that store bills:

   ```console
   sudo -E infrastructure/provision.sh configs
   sudo -E $C restart gateway mail
   ```

5. Copy the bills saved before this step. Check first, then copy:

   ```console
   sudo -E infrastructure/provision.sh copy-bill-originals --check
   sudo -E infrastructure/provision.sh copy-bill-originals
   ```

   It prints how many originals were in both buckets, how many it copied, and how
   many deletion records it copied. Run it again: it should copy nothing.

The copy step reads the bill list from the database, so it never copies back an
erased bill. It checks each original's fingerprint before it copies it, and it
stops at the first original that fails. `Lost from both` above 0 means a bill whose
original is in neither bucket. Such a bill shows "Original failed its check".

### Restore after losing the `syd1` bucket

Bills fail to open until the `syd1` bucket holds the originals again.

1. Create a new private bucket in `syd1`, as in step 3.1, and give the key access.
2. Put its name in `"spaces"` in `site.json`, then write the configs and restart,
   as in "Turn it on", step 4.
3. Run `copy-bill-originals`. It copies every original and deletion record from the
   `sgp1` bucket.

## 13. Alerts

Healthchecks.io emails you when a check fails or goes quiet. Two checks receive
check-ins from MarkOS:

- **`markos-gateway`:** every 5 minutes while the gateway reaches the database, and a
  failure at once when saving, reading or erasing a bill original fails.
- **`markos-mail`:** after each mail pass that did work, at least every 15 minutes
  while Gmail is connected, and a failure at once when a pass fails. Revoked Gmail
  access shows as `google_revoked`.

A check-in carries only a fixed failure code, such as `save-write`, never IDs or
content. If a check-in fails, the log shows `"event": "checkin_failed"`, and MarkOS
keeps running.

### Turn it on

1. Create a free account at https://healthchecks.io. Your sign-up email gets the
   alerts.
2. In the project, open **Settings**. Under **Ping key**, click **Create**, and copy
   the key.
3. Add two checks. Click **Add Check**, then **Edit** the name and the schedule:

   | Name | Slug | Period | Grace |
   |---|---|---|---|
   | `markos-gateway` | `markos-gateway` | 5 minutes | 10 minutes |
   | `markos-mail` | `markos-mail` | 15 minutes | 30 minutes |

4. On the Droplet, store the ping key:

   ```console
   sudo -E infrastructure/provision.sh put-secret healthchecks-ping-key
   ```

5. Add `"alerts": true` to `/etc/markos/site.json`, at the top level. Then write the
   configs:

   ```console
   sudo -E infrastructure/provision.sh configs
   ```

6. From now on, every Compose command needs the alerts file too. Set `C` again in
   every new shell:

   ```console
   C="docker compose -f $F.yml -f $F-mail.yml -f $F-alerts.yml"
   ```

7. Start the new configs: `$C up -d --wait --force-recreate gateway mail`
8. Within 15 minutes, both checks should show **up** in Healthchecks.

If you disconnect Gmail on purpose, pause the `markos-mail` check, or it alerts after
45 minutes.

### Site and Droplet alerts in DigitalOcean

Healthchecks only receives check-ins, so it can't see the public site. DigitalOcean's
free monitoring covers that:

1. **Uptime:** in **Monitoring > Uptime**, create a check for
   `https://<domain>/app/privacy`, a page that needs no sign-in. Turn on the email
   alert for **Down**.
2. **Resources:** in **Monitoring > Resource Alerts**, create alerts for the `markos`
   Droplet: disk use above 80% and memory use above 90%, each for 5 minutes.
3. **Certificate:** in **Insights > Alerts**, create a rule for the uptime check with
   the metric **Uptime: SSL Certificate Expiry (days)**. Set the condition to **`<` 14**
   over 5 minutes. Check the direction: `>=` fires all the time, because a healthy
   certificate has more than 14 days left. The certificate renews itself well before
   14 days are left, so this alert means renewal failed.

## Verified on the first run

Checked on 2026-11-29:

1. The Supabase `postgres` role can create roles and grant `CREATE` on the
   `postgres` database (step 6.6).
2. The containers reach the Supabase host through the IPv4 add-on (step 2.5).
3. Spaces offers access keys limited to one bucket (step 3.2).
4. The `sub` from the OAuth Playground (step 1.6) matches the `sub` in MarkOS's own
   sign-in.

## Known gaps

1. The production issuer keeps the issuer name `synthetic-issuer`. It is an
   internal label stored in every account row, and users never see it. Renaming it
   needs a migration that rewrites those rows, so it stays (owner decision, 2026-11-28).

## Stop and remove

`sudo -E $C down` stops every service and keeps the RabbitMQ and Caddy volumes.
PostgreSQL data stays in Supabase. Delete cloud resources only by hand, in the
provider consoles.
