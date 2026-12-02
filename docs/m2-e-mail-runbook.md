# M2-E production mail runbook

Status: not run yet. Mark runs each step by hand, in order. The plan is in
[m2-e-production-mail.md](m2-e-production-mail.md). The gate is the
[M2-E gate checklist](m2-gmail.md#m2-e-gate-checklist).

This runbook connects one real Gmail mailbox, read-only, to the M7 production host.
It needs no code change. MarkOS never sends, changes or deletes mail. Gmail filters,
not MarkOS, file bill emails under a label.

The rules of the [M7 runbook](m7-runbook.md#rules-for-every-step) apply. Never paste a
secret into a command, a chat, an issue or the repository. Stop at the first failure.

Below, `<domain>` is `markos.mcguyver.com` and `<project-id>` is the ID of the new mail
project.

## 1. Mail Google Cloud project (gate item 3)

1. Sign in to Google Cloud as the mailbox's own Google account. Create a new project
   for mail. Do not reuse the sign-in project `markos-516100`. Record the project ID.
2. Link a billing account only if Google asks. In November 2026, enabling the APIs below
   did not need one.
3. Open **APIs & Services → Library**. Enable **Gmail API** and **Cloud Pub/Sub API**.
4. Open **APIs & Services → Enabled APIs & services**. Disable every other API in the
   list. If Google refuses because Pub/Sub depends on an API, keep it and note its name.
   Keep the **Identity and Access Management (IAM) API** enabled: step 3.5 needs it to
   create the push service account.
5. Open **Google Auth Platform** and click **Get started**. Set the app name
   `MarkOS mail`. Choose **External** (Google did not offer Personal mode in November
   2026; see decision 9 in [the Gmail plan](m2-gmail.md)).
   - Set the privacy policy link to `https://<domain>/app/privacy`. The page is public.
   - Under **Audience**, click **Publish app**, so the status is **In production**. An
     app left in **Testing** gets refresh tokens that expire after 7 days.
   - Do not submit the app for verification. Google then shows an unverified-app
     warning at consent (step 7.3).
6. Under **Data access**, add one scope: `https://www.googleapis.com/auth/gmail.readonly`.
   Add no other Gmail scope.

## 2. OAuth client (gate item 4)

1. Under **Google Auth Platform → Clients**, create a **Web application** client.
2. Add one authorized redirect URI: `https://<domain>/api/v1/mail/callback`. Add no
   JavaScript origin.
3. Record the client ID. Keep the client secret for step 5.

## 3. Pub/Sub (gate items 5, 6 and 7)

1. **Topic.** Open **Pub/Sub → Topics** and create the topic `gmail-alerts`. Clear
   **Add a default subscription**.
2. **Gmail publisher.** On the topic, open **Permissions → Add principal**. Add
   `gmail-api-push@system.gserviceaccount.com` with the role **Pub/Sub Publisher**.
   Grant it on this topic only, not on the project.
3. **Dead-letter topic.** Create a second topic, `gmail-alerts-dead`, again without a
   default subscription.
4. **Dead-letter check.** On `gmail-alerts-dead`, create a **Pull** subscription,
   `gmail-alerts-dead-check`, with 7-day retention and expiry **Never**. No MarkOS code
   reads it. You look at it in the console, as in step 9.
5. **Push account.** Open **IAM & Admin → Service accounts**. Create the service
   account `gmail-push`. Grant it no roles. Record its email:
   `gmail-push@<project-id>.iam.gserviceaccount.com`.
6. **Push subscription.** On `gmail-alerts`, create a subscription `gmail-alerts-push`:

   | Setting | Value |
   |---|---|
   | Delivery type | Push |
   | Endpoint URL | `https://<domain>/api/v1/mail/alerts` |
   | Authentication | Enabled, service account `gmail-push` |
   | Audience | `https://<domain>/api/v1/mail/alerts` |
   | Acknowledgement deadline | 10 seconds |
   | Message retention | 7 days |
   | Expiration | Never |
   | Dead lettering | Enabled, topic `gmail-alerts-dead`, 5 delivery attempts |

   The console may say the Pub/Sub service agent needs roles to forward dead
   letters. Accept the grants it offers. Check them against Google's dead-letter page.
   Record the grants for the runbook.

Until step 6, pushes to the endpoint fail with 404. That is expected. Gmail sends
nothing until the first connect.

## 4. Gmail filters (gate item 10, part 1)

Do this before you connect, so bill emails are already labelled.

1. In Gmail, create the label `Financial/Riverhills/Electricity` if it does not exist.
2. For each electricity supplier, create a filter
   (**Settings → Filters and Blocked Addresses → Create a new filter**):
   - **From:** the supplier's sending address.
   - **Apply the label:** `Financial/Riverhills/Electricity`.
   - **Skip the Inbox (Archive it).**
   - **Also apply filter to matching conversations**, so old bills get the label too.
     MarkOS imports labelled bills back to 2020.
3. Find the label's ID. Gmail shows names, and MarkOS needs the ID.
   - In the [OAuth 2.0 Playground](https://developers.google.com/oauthplayground),
     authorize the scope `https://www.googleapis.com/auth/gmail.readonly`.
   - Exchange the code. Send a GET request to
     `https://gmail.googleapis.com/gmail/v1/users/me/labels`.
   - Find `Financial/Riverhills/Electricity` in the response. Record its `id`, for
     example `Label_123`.
   - Remove the Playground's access at
     [Google Account → Third-party connections](https://myaccount.google.com/connections).

## 5. Secret and site file

On the Droplet, in `/opt/markos`, with `MARKOS_IMAGE_TAG` and `MARKOS_DOMAIN` set as in
M7 step 4.

1. Store the mail client secret from step 2.3, at the hidden prompt:

   ```console
   sudo -E infrastructure/provision.sh put-secret mail-google-client-secret
   ```

2. Add a `mail` section to `/etc/markos/site.json` with `sudo nano`. Put it after the
   `spaces` section, and add a comma after the `spaces` closing brace:

   ```json
   "mail": {
     "enabled": true,
     "google_client_id": "<client-id-from-step-2.3>",
     "pubsub_topic": "projects/<project-id>/topics/gmail-alerts",
     "push_account": "gmail-push@<project-id>.iam.gserviceaccount.com"
   }
   ```

3. Write the configs. It should print `Written: gateway, mail`:

   ```console
   sudo -E infrastructure/provision.sh configs
   ```

4. Add the mail service identity to the database:
   1. Store the Supabase administrator connection, as in M7 step 6.4.
   2. Run `sudo -E infrastructure/provision.sh database`. It should end with
      `Database ready.`
   3. Delete the administrator connection, as in M7 step 6.7.

## 6. Start with mail on

1. From now on, every Compose command needs the mail file. Set these again in every
   new shell. Compose needs both variables, even to read logs:

   ```console
   cd /opt/markos && export MARKOS_IMAGE_TAG=$(git rev-parse --short HEAD)
   export MARKOS_DOMAIN=<domain> F=infrastructure/compose.production
   C="docker compose -f $F.yml -f $F-mail.yml"
   ```

   A Compose command without the mail file recreates the gateway without its mail
   secrets, and the gateway then fails its health check. With alerts on, add
   `-f $F-alerts.yml` as well ([m7-runbook.md](m7-runbook.md), step 13).

2. Start, then check that all 10 services are `healthy`, including `mail`:

   ```console
   sudo -E $C up -d --wait && sudo -E $C ps
   ```

3. A push without a token must get 401. It needs a JSON body: without one, the
   gateway answers 400 before it checks the token. This prints `401`:

   ```console
   U=https://<domain>/api/v1/mail/alerts
   curl -s -o /dev/null -w '%{http_code}\n' -H 'content-type: application/json' -d '{}' $U
   ```

## 7. First connect (gate item 10, part 2)

1. Open `https://<domain>`, sign in, and open **Mail**.
2. In **Allowed Gmail label IDs**, enter the label ID from step 4.3, such as
   `Label_123`, not the label name. Enter it before you click **Connect Gmail**.
3. Google warns that it hasn't verified the app. Click **Advanced**, then **Go to
   MarkOS mail**. Check that the app name is `MarkOS mail` and that it asks only to
   read email. Allow it.
4. The Mail page should say "Gmail is connected. The first import starts shortly." It
   should list the label ID under **Allowed labels**.
5. Reload after a minute. The page should say "Change alerts are active until …".
   This confirms the watch, and so the watch filter value `INCLUDE` (gate item 10).
6. Under **Bill label**, choose the same label ID. The form is at the bottom of the
   page, below every mail record. Click **Save bill label** and
   confirm.
7. Reload after a few minutes. Check the counts under **Bills from mail**, and that
   **Mail records** lists the labelled messages. Bills in **Bills to review** stay in
   Gmail. Supplier notices, such as price changes and planned outages, are not bills.
   They count as **unsupported** under **to review**, which is correct.

## 8. Gmail checks (gate item 10)

1. The message-part selector. If Gmail refused it, the mail pass fails and nothing is
   imported. Each failed pass writes one log line. This should print nothing:

   ```console
   sudo -E $C logs mail | grep pass_failed
   ```

   A refused selector would show as
   `{"component": "mail", "event": "pass_failed", "error": "google", "operation": "message", "status": 400}`.
   The line holds only fixed codes and the HTTP status, never tokens, label IDs or
   mail. `"error": "google_revoked"` means the Google access was revoked: connect
   again from the Mail page. `"google_reason": "rateLimitExceeded"` means Gmail's
   per-user quota was hit. MarkOS paces its calls and retries, so this should clear.

2. Open **Electricity bills**. An imported bill should show its figures and answer
   "How much is due?" with a citation.

Send Claude the Mail page and the output of step 8.1.

## 9. Regular checks

- Once a week, open `gmail-alerts-dead-check` in the Pub/Sub console and pull
  messages. It should be empty. A dead letter loses no mail: the next sync reads from
  the last history ID.
- The Mail page shows when change alerts expire. MarkOS renews them daily.

## Turn mail off

1. On the Mail page, click **Disconnect Gmail**. MarkOS stops the watch, revokes its
   Google access and deletes the token. Stored records are kept.
2. Stop the mail process while `C` still has the mail file:
   `sudo -E $C rm -sf mail`.
3. In `/etc/markos/site.json`, set `"enabled": false`. Run
   `sudo -E infrastructure/provision.sh configs`. It should print `Written: gateway`.
4. Set `C` back to the M7 value, then run `sudo -E $C up -d --wait`.
5. To delete everything at Google, delete the mail project in the Google Cloud console.
