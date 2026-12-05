# VartaLang Leads
Python 3.9+, zero third-party packages (standard library + SQLite).

## Start locally
1. Copy `.env.example` to `.env` and set `DASHBOARD_PASSWORD`.
2. Run `python app.py serve` and open `http://localhost:8000` (user `admin`).

Dashboard features:
- Search (`q`) across name, email, phone, website, detail, and source
- Filter by lead type (`role`), pipeline `status`, and `opted_in`
- Export CSV (preserves active filters, guards against formula injection)
- Add leads manually (`+ Add Lead Manually`) and update statuses inline
- Unauthenticated health endpoint at `/health`

## Get leads
- **Companies**: add one website per line to `sites.txt`, then run `python app.py scan sites.txt`.
  Collects only shared role mailboxes (`info@`, `hr@`, `careers@`, ...) and respects `robots.txt`.
- **Spreadsheets**: fill `leads_template.csv`, then run `python app.py import file.csv "source name"`.
  10-digit phone numbers are normalized as Indian (`+91`).
- **Educators and learners**: share your WhatsApp number or a `wa.me` link; the bot records them.
  The scanner is not for collecting individuals' contacts.

## WhatsApp setup
1. Create a Meta developer app, add WhatsApp, and register a business phone number.
2. Fill the `WA_*` values in `.env` (or your hosting environment).
3. Host the app behind HTTPS with persistent storage for `DB_PATH` and set the webhook URL to
   `https://YOUR-DOMAIN/webhook` with your `WA_VERIFY_TOKEN`. Subscribe to the `messages` field.
4. Send `"hi"` to the number and test all three paths (learn, teach, hire).

## Follow-ups
Send a Meta-approved template (language `en`) only to opted-in leads who have not already received it:
- All opted-in leads: `python app.py broadcast TEMPLATE_NAME`
- Filtered by lead type (`company`, `educator`, `learner`): `python app.py broadcast TEMPLATE_NAME company`
- Preview count without sending: `python app.py broadcast TEMPLATE_NAME --dry-run`

Sent `(lead_id, template)` pairs are recorded in the `broadcasts` table so re-running the same
template skips leads who already received it.

## Hosting / Deployment
- **Docker**:
  ```bash
  docker build -t vartalang-leads .
  docker run -d -p 8000:8000 -v vartalang_data:/data --env-file .env vartalang-leads
  ```
- **Render**: `render.yaml` configures a Python web service with `/health` check and a persistent `/data` disk for `leads.db`.
- **Procfile**: included for PaaS hosts (`HOST=0.0.0.0 python app.py serve`). Ensure the platform attaches persistent storage for `DB_PATH`.

## Not included yet
Email sending, lead scoring, scheduled follow-ups, automatic company discovery.

## Tests
`python -m unittest discover tests`
