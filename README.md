# DIPOWER Sales & Marketing CRM — 2027

**Marketing upgrade:** Email workspace (Gmail API), campaign management, lead capture, LinkedIn/Instagram publishing adapters, Google Analytics reporting, website tracking bridge, and integration register. Read `MARKETING_SETUP.md` for full provider setup, limitations, and test instructions. External integrations require credentials; mock-tested, not live-connected.

A real, private, multi-user web application. The original 2027 DIPOWER sales workspace is connected to a Python HTTP API and a durable SQLite database. On the first startup it imports the 118 companies, 472 contact slots, 12 monthly plans, 14 playbook items and 11 market/competitor entries from the original Excel-derived workspace. No fake RFQs or orders are seeded. All financial targets and historical import/contact evidence retain their original planning/verification caveats.

## 1. Start the application (Windows, macOS, Linux)

Requirements: Python 3.10 or newer; a current browser. No external Python packages, Node installation, internet service or database license is needed for local use.

1. Extract this ZIP to a normal folder (not inside the ZIP).
2. Open a terminal in that folder. On Windows you can double-click `START_WINDOWS.bat` (Python must already be installed).
3. Run `python server.py` (on Windows `py -3 server.py`; on some systems `python3 server.py`).
4. On the first run only, enter your preferred administrator username and a strong password of at least 12 characters. There is no bundled default password. Do not share credentials in chat or store them in this source archive.
5. Keep the terminal open, then open **http://127.0.0.1:8765** in your browser. Sign in with the credentials you just chose.
6. Use **Team & audit → + User** to create accounts for colleagues. You can stop the server with Ctrl+C and restart it without losing data.

The database is created at `data/dipower.sqlite3`. Do not delete this file or move it while the server is running. The application does not rely on localStorage for CRM data. It uses server-generated revision numbers; independent clients refresh shared records every 30 seconds when they are not editing. Concurrent non-overlapping record edits are merged automatically; conflicting edits to the same record are rejected with options to export the unsaved draft or reload. This is polling-based synchronization, not WebSockets.

## 2. Access roles

| Role | What the server allows |
|---|---|
| Administrator | Edit all business records, settings/monthly plans, create/disable users, change roles, access audit, restore workspace JSON, upload/delete files |
| Sales | Edit companies, contacts, RFQs/orders, tasks, activities, playbook and market intelligence; upload files; delete own files |
| Finance | Edit landed cost and cash collected on existing orders, edit monthly operating expense budgets; upload files; delete own files |
| Viewer | Read-only business data and document downloads |

All signed-in roles can see the entire shared CRM data set, including financial fields, and export JSON/CSV. This version does not enforce account-level/territory-level secrecy or a separate confidential margin permission. Only administrators see user management and audit history. Define narrower permissions before allowing outside contractors to sign in. No public account registration is available.

For every order, set RFQ reference, amount, cost, owner, close date and stage. Only Won opportunities in 2027 contribute to booked sales. Cash collected is distinct. Booked orders are not an accounting ledger, invoices or tax reporting.

## 3. Documents and audit

Upload PDFs, spreadsheets, documents, drawings or ZIP archives (10 MB per file) through Documents. Each file is linked to a company and optionally a particular opportunity. Files are stored inside SQLite and served as downloads, never executable web content. Audit records capture authenticated user, timestamp, action and affected record IDs. The app does not include antivirus scanning, document versioning or a general-purpose file management platform. Upload trusted files only.

## 4. Office network or hosted deployment

By default the application listens on localhost, so other computers cannot reach it. To pilot over a *trusted private office LAN only*, run `python server.py --host 0.0.0.0 --port 8765`, open the machine firewall only to the private office network, and use its LAN IP. Plain HTTP over the LAN is not suitable for sending confidential information or passwords across untrusted networks. Prefer HTTPS for office users as well.

For public or production access, deploy on a private server or VPS behind an HTTPS reverse proxy. Do not expose Python's built-in development-oriented HTTP server directly to the public internet. Example: bind the app to 127.0.0.1:8765; configure your authorized DNS `crm.<your-domain>` to the server; use Caddy or Nginx with TLS, proxy to 127.0.0.1:8765, and set `DIPOWER_SECURE_COOKIE=1` before starting the app. Preserve the original Host header. Restrict inbound ports to HTTPS (and HTTP only for certificate provisioning/redirection). The Python server is a single-process small-team implementation; for a high-volume production deployment, use a hardened application server framework and PostgreSQL, and run an independent security review. No live server, DNS record, TLS certificate or domain is provisioned by this package.

Optional Docker convenience (local pilot): `docker compose run --rm crm python server.py --init-admin` to create an admin interactively, then `docker compose up -d`. Visit localhost:8765. The Compose bind mount retains the database under `./data`. For an HTTPS host, configure the reverse proxy and secure cookie environment as above. Docker build/deployment itself requires Docker and access to its base image; it was not executed in the build environment.

Environment options:

- `DIPOWER_DB`: SQLite database path (default `data/dipower.sqlite3`).
- `DIPOWER_HOST`: bind address, default `127.0.0.1`.
- `DIPOWER_PORT`: HTTP port, default `8765`.
- `DIPOWER_SECURE_COOKIE`: set `1` only behind HTTPS.
- `DIPOWER_ADMIN_USER`, `DIPOWER_ADMIN_PASSWORD`: optional first-run setup secrets for automated deployments. Use a secret manager or scoped environment, not committed files. They do not change an existing account.

## 5. Backups

### Full database backup (recommended)

Run `python server.py --backup backups/dipower-2027-01-01.sqlite3` (choose a unique date/time filename). This uses SQLite's online backup API; it includes the workspace, accounts, password hashes, uploaded documents, and audit log. Store the backup securely off the server, with access controls. Test restoration on a separate instance. To restore, stop the server, keep a copy of the current database, ensure no other process is using it, remove stale WAL/SHM files after shutdown, and use the chosen backup as the configured database. Restart and verify. Existing session records can also be in the backup, so restrict it carefully and rotate credentials if the backup is exposed.

### Workspace JSON export

The UI can export a business-record snapshot, including unsaved drafts. An administrator can restore it (with confirmation). This does not include user records, document blobs or audit history. It is not a full backup. The server rejects restores that would break links to uploaded documents. Import an old offline workspace JSON only after exporting current records; restore replaces the workspace rather than merging. Account/delivery record references may be affected by restoring older data; keep a full backup first.

## 6. Tests

`python tests/test_backend.py` launches its own temporary database and server; it does not touch production data. It checks seed totals, authentication, CSRF, role permissions, persistent saves, stale write rejection, file upload/download authorization, audit records, user disabling, password rotation, server restart and database backup. `node --check tests/frontend.js` checks frontend JavaScript syntax, and `node tests/test_frontend.cjs` tests rendering logic, form callbacks, financial calculations, role-aware controls and merge behavior using a simulated DOM if Node is available; this file is a copy of the inline script for checking only. No live browser was available in the build environment for full UI end-to-end visual verification. Complete an acceptance test with actual users before production launch.

## 7. Important boundaries

This is a functional centralized CRM, not a publicly deployed SaaS or a certified production security product. Passwords are salted PBKDF2-SHA256 hashes; sessions use random tokens, HTTP-only SameSite cookies, expiration and server-side CSRF validation. Role restrictions and optimistic revisions are checked on the server, not merely in the browser. The code has not undergone independent penetration testing. No email sending, tender feed, bank integration, automated background alerts, antivirus service, or accounting integration is connected. Follow-up reminders are visible in the tasks dashboard. Source links and lead details still require verification, and projected account sales are targets rather than signed POs. Use responsible data access, regular backups and HTTPS before distributing credentials.

## File map

- `server.py`: HTTP endpoints, SQL schema, authentication, role checks, audit, document handling and backup command.
- `public/index.html`: interactive DIPOWER frontend.
- `seed/workspace.json`: original account, contact, plan, market and playbook data (private server-side).
- `tests/test_backend.py`: operational HTTP and database integration tests.
- `tests/frontend.js`: extracted inline JavaScript for syntax checking.
- `START_WINDOWS.bat`, `START_MAC_LINUX.sh`: local startup scripts.
- `Dockerfile`, `compose.yaml`: optional local Docker packaging.
