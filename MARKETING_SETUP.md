# DIPOWER CRM — Marketing, Gmail and website integration

This upgrade preserves the original sales CRM and database. It adds Email and Marketing pages for administrators and sales users. Existing SQLite data is retained; stop the old server, take a full database backup, replace the application files with this release, and point `DIPOWER_DB` to the existing database. New marketing tables are created automatically. Do not replace an existing database with the seed file. The upgrade adds actual server-side routes, not static design screens. External provider calls require authorized accounts and were tested with mocked responses, not production credentials.

## 1. Shared Gmail mailbox

Use a dedicated company mailbox, e.g. sales@your-company-domain (Google Workspace or Gmail), not a personal mailbox. Administrators and sales users can read and send from that shared account. Finance and viewer users cannot access email or marketing routes. Drafts and signatures are individually assigned to CRM users. Outbound communications are audited with Gmail message IDs; select a company in compose or link a received message to associate correspondence with its CRM record.

The mailbox supports Inbox, Unread, Sent, Starred, All Mail, Spam, Trash and local private Drafts; Gmail search and pagination; compose, reply, reply all, forward, Cc/Bcc, user signature, attachment send (3 MB total), attachment download (10 MB), mark read/unread, star, archive/trash/restore; and creation of a lead from a selected message. Incoming Gmail messages are loaded when opening/refreshing the mailbox; they are not automatically converted to leads. Forwards quote plain text; download and reattach original attachments if you choose. Gmail drafts are not synced to CRM local drafts; attachments are not retained in local saved drafts. This release uses plain-text messages and does not include all enterprise Outlook/Zoho features, custom Gmail label management, rich HTML editor, automatic inbox push, multiple simultaneous mailboxes, integrated calendar or offline mailbox synchronization.

### Authorize Google Gmail API

1. Create/select a Google Cloud project, enable Gmail API, configure OAuth consent screen, and create a suitable OAuth client ID. Configure it for your organization's account policy and authorized redirect URI; obtain authorization from the owner of the shared business mailbox. Scope: `https://www.googleapis.com/auth/gmail.modify` (read, send, label modification). This scope is restricted and your use may require Google verification/security assessment or organization-only configuration. Do not put passwords or OAuth secrets in the CRM browser or share them in chat.
2. Obtain an access token (short-lived) or an offline refresh token via your approved OAuth flow. The supplied backend accepts a temporary token OR a refresh token/client ID/client secret and renews access tokens using Google's token endpoint. A separate in-app OAuth consent-flow wizard is not implemented. Your developer must complete authorization through an approved Google OAuth client before entering the server variables.
3. Set these private environment variables on the server (restart after changes):
   - `DIPOWER_GMAIL_MAILBOX` — authorized mailbox email; if blank, the backend reads the Gmail profile.
   - `DIPOWER_GMAIL_ACCESS_TOKEN` — temporary test token (alternative to the next three).
   - `DIPOWER_GMAIL_CLIENT_ID`, `DIPOWER_GMAIL_CLIENT_SECRET`, `DIPOWER_GMAIL_REFRESH_TOKEN` — long-lived authorization setup, use server secrets.
4. Open Email. Refresh Inbox. Verify the intended mailbox and send a test email only to an authorized test address. The service never sends on launch.
5. Update your signature via Email → Signature. Use the signed-in user's name and business contact details. Review recipient and CC fields before replying or forwarding.

Official documentation: https://developers.google.com/workspace/gmail/api/auth/web-server and https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.messages/send

## 2. Email marketing campaigns

Company contact research is not marketing consent. Imported target contacts are **not automatically enrolled**. Capture a website inquiry or add a lead, obtain documented opt-in, and record the evidence. The campaign audience is opted-in leads, optionally filtered by source. Leads with a suppression record are excluded. A campaign requires name, subject, text and optional planned date; personalize with `{{name}}` and `{{company}}`. Campaigns are manually sent in batches of up to 10 to avoid unbounded sends. Each campaign/recipient is reserved before sending, which prevents ordinary repeated sends. Uncertain/failed attempts are not retried automatically; reconcile against Gmail Sent before creating a new campaign. A campaign's content is locked after delivery attempts start. Reports count provider acceptance, not delivery, read receipts, opens or clicks. No tracking pixels are deployed.

Set `DIPOWER_PUBLIC_CRM_URL` to the real HTTPS public URL of this CRM (e.g. `https://crm.your-domain.com`). A per-recipient unsubscribe link is appended; the recipient sees a confirmation page and can unsubscribe without a CRM account. Suppression is applied to all future CRM marketing campaigns. Gmail is suitable only for modest, authorized correspondence/campaigns within account limits and policies. For substantial mailing lists, use an approved email marketing platform via the integration register or extend the sending adapter. Confirm required sender address, privacy notices, opt-in and other obligations with your compliance team. No live campaign has been sent.

## 3. LinkedIn and Instagram

Marketing → Social planner supports a draft content calendar and explicit Publish button. There is no automatic scheduled worker. Set the planned date and approve/publish manually. Status becomes Published only after the provider responds successfully; timeouts/uncertain attempts remain marked for reconciliation. Verify in the social account before repeating a failed attempt.

**LinkedIn company page text posts** — configure `DIPOWER_LINKEDIN_ACCESS_TOKEN`, `DIPOWER_LINKEDIN_AUTHOR` (e.g. `urn:li:organization:123456`), `DIPOWER_LINKEDIN_VERSION` (a currently supported YYYYMM API version). LinkedIn generally requires approved Community Management access, `w_organization_social`, and an authorized company-page role. The adapter supports text posts only, not image/video upload, direct messages, profile scraping, comments, ad management or LinkedIn personal profiles. Official API: https://learn.microsoft.com/en-us/linkedin/marketing/community-management/shares/posts-api

**Instagram professional account, single image + caption** — configure `DIPOWER_INSTAGRAM_ACCESS_TOKEN`, `DIPOWER_INSTAGRAM_USER_ID` (numeric), `DIPOWER_INSTAGRAM_VERSION` (current supported vN.N). This implementation uses Instagram Login / graph.instagram.com, with `instagram_business_basic` and `instagram_business_content_publishing`, subject to Meta authorization and app review. Supply a public HTTPS image URL that Meta can retrieve; Instagram creates a media container then publishes it. Some media may require time to process; reconcile uncertainty manually. Reels, carousels, comments, DMs, ad management and full social inbox synchronization are not implemented. Official changelog: https://developers.facebook.com/docs/instagram/platform/instagram-api/changelog/

Approved LinkedIn/Meta lead-form integrations can forward permitted inquiries through the generic webhook (section 5). Direct lead-form sync and social inbox require additional provider-specific API access and are not activated by configuring the post adapters.

## 4. Website tracking, inquiries and Google Analytics 4

**Website visits are anonymous** until a person voluntarily submits contact information, for example via a quote/request/contact form. Google Analytics supplies aggregate reporting, not names/emails. Never turn an anonymous visitor into a falsely identified lead. Each real web form inquiry becomes a CRM lead with website source, consent, message, and permitted UTM attribution. The tracker keeps only a session ID, page PATH, consented event type and UTM attribution; it strips query strings from page paths and does not collect form input or email addresses as analytics events. Do not put personal information in UTM tags or page paths. Website visitor consent must be implemented by the website's consent controls. Tracking only starts when the website invokes `consent(true)`; pass false when permission is withdrawn. Incoming origin is allow-listed and basic rate limits are applied; configure bot protection/rate limiting at the HTTPS proxy before real public use.

Set `DIPOWER_WEB_ORIGINS` to your actual website origin(s), comma-separated, without trailing path, e.g. `https://www.dipower.example,https://dipower.example`. Add the tracker to the company website and integrate with your consent banner:

```html
<script src="https://crm.your-domain.com/marketing-tracker.js"></script>
<script>
  // Call ONLY after the user accepts analytics cookies/tracking.
  // window.DipowerMarketing.consent(true);
  // When consent is withdrawn: window.DipowerMarketing.consent(false);
  // On product click: window.DipowerMarketing.track('product_click');
  // On contact click: window.DipowerMarketing.track('contact_click');
  // After the inquiry form is explicitly submitted:
  // await window.DipowerMarketing.lead({name, email, company, phone, message,
  //   contactConsent: true, marketingConsent: separateOptionalMarketingCheckbox});
  // Only show success after the returned promise resolves.
</script>
```

`contactConsent` is an explicit request/permission to respond to the inquiry. `marketingConsent` is a separate optional affirmative choice. Use a properly disclosed, unchecked opt-in box and record appropriate evidence; never automatically opt in all inquiries. For a real website form, implement server-side validation, bot protection, a privacy notice and actual checkbox behavior. A working example is supplied in `website_example.html`; edit CRM URL and host from an allowed origin. Existing website CMS changes and domain setup are not done by this package.

**GA4 reporting**: enable Google Analytics Data API, authorize an account with access to the desired GA4 property using `https://www.googleapis.com/auth/analytics.readonly`, and set `DIPOWER_GA4_PROPERTY` to the numeric property ID (not G- measurement ID). Set either `DIPOWER_GA4_ACCESS_TOKEN` or `DIPOWER_GA4_CLIENT_ID`, `DIPOWER_GA4_CLIENT_SECRET`, `DIPOWER_GA4_REFRESH_TOKEN`. Click Marketing → Website & GA4 → Refresh GA4 report. It retrieves 30-day sessions, active users, page views and key events by default session channel group. Active users across channels may overlap; don't sum them as a unique audience. The tracker and GA4 are distinct collection systems: GA4 requires the existing website's Google tag and proper consent settings. The CRM does not install GA4 tags by itself. Official endpoint: https://developers.google.com/analytics/devguides/reporting/data/v1/rest/v1beta/properties/runReport

## 5. Future integration register and generic lead webhook

Create a requirement with name, purpose, owner and status in Marketing → Integrations. Use it for WhatsApp, Telegram, ads, trade databases, tenders, other email providers, automation or additional website domains. Do not enter secrets into notes. Additional providers require their actual connectors.

Generic server-to-server endpoint: `POST https://crm.your-domain.com/api/public/webhook` with `Content-Type: application/json`, secret `X-Dipower-Key` matching `DIPOWER_WEBHOOK_SECRET` (minimum 24 characters, randomly generated), and payload:

```json
{"eventId":"crm-provider-event-123", "source":"Authorized LinkedIn lead form", "name":"Example", "company":"Example company", "email":"customer@example.com", "phone":"", "message":"Pump seal enquiry", "campaign":"2027-energy", "contactConsent":true, "marketingConsent":false}
```

The source system must be authorized for the data and verify user consent before submission, and must keep the key private. Duplicate source+eventId submissions are ignored. Generic webhook support is not automatic LinkedIn/Instagram lead synchronization. A developer can implement the provider's authenticated webhook verification/field mapping in a separate connector; do not expose the secret in browser JavaScript. Use HTTPS.

## 6. Environment setup on Windows (PowerShell)

Use private deployment environment variables (or a secret manager), e.g. `$env:DIPOWER_WEB_ORIGINS='https://www.your-domain.com'`; do not paste real secrets into documentation or public scripts. Set OAuth values from your approved credential setup. Then `py -3 server.py`. On Linux/macOS use `export DIPOWER_WEB_ORIGINS=...`; on Docker use a private environment or secrets configuration, not committed into compose YAML. Review `README.md` for server deployment and backups. The new marketing tables, leads, campaign deliveries and drafts are included in the full SQLite database backup. Workspace JSON export is sales-only; it does not replace a full marketing database backup.

## 7. Validation and boundaries

`python tests/test_backend.py` tests the original CRM database and API. `python tests/test_marketing.py` launches an isolated server with temporary data and *mocked external provider calls*, tests the real HTTP interface, permissions, consent, webhooks, email MIME construction, drafts/signatures, campaign duplicate protection, social publishing adapters and GA4 mapping. No real emails or social posts are sent during tests. `node tests/test_frontend.cjs` checks UI rendering and original logic using a simulated DOM. Browser visual/acceptance testing and live provider authorization remain required. Use HTTPS, regular backups, limited user access, and an independent security review before public deployment. Marketing API calls happen in real time only when the relevant user chooses the action; there is no background send worker, email provider quota monitor, automatic lead enrichment, guaranteed delivery or paid advertising integration.
