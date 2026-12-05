"""Run: python app.py serve | scan sites.txt | import leads.csv SOURCE | broadcast TEMPLATE [ROLE] [--dry-run]"""
import base64, csv, hashlib, hmac, html, io, json, os, secrets, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlparse
import bot, db, scraper

CSRF = secrets.token_hex(16)

def load_env(path=".env"):
    """Load key=value pairs from .env into os.environ without overriding existing vars."""
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                s = line.strip()
                if "=" in s and not s.startswith("#"):
                    k, v = s.split("=", 1)
                    k, v = k.strip(), v.strip()
                    if len(v) >= 2 and v[0] == v[-1] and v[0] in ('"', "'"):
                        v = v[1:-1]
                    os.environ.setdefault(k, v)

def query(con, role="", status="", opted_in="", q=""):
    """Fetch filtered lead rows from the database."""
    return db.query_leads(con, role=role, status=status, opted_in=opted_in, q=q)

def safe_cell(v):
    """Prevent spreadsheet formula injection in CSV cells."""
    v = "" if v is None else str(v)
    return "'" + v if v[:1] in ("=", "+", "-", "@") else v

def to_csv(rows):
    """Serialize lead rows to a CSV string."""
    out = io.StringIO()
    cols = ["id", "role", "name", "email", "phone", "website", "detail", "source", "status", "opted_in", "opted_in_at", "created"]
    w = csv.writer(out)
    w.writerow(cols)
    for r in rows:
        w.writerow([safe_cell(r[c]) for c in cols])
    return out.getvalue()

def _safe_next(target):
    target = (target or "/").strip()
    return target if target.startswith("/") and not target.startswith("//") else "/"

def _filter_qs(filters):
    clean = {k: v for k, v in filters.items() if v}
    return ("?" + urlencode(clean)) if clean else ""

def dashboard(con, filters=None, notice=""):
    """Render the HTML lead management dashboard."""
    filters = filters or {}
    role = filters.get("role", "")
    status = filters.get("status", "")
    opted_in = filters.get("opted_in", "")
    q_text = filters.get("q", "")
    e = lambda v: html.escape("" if v is None else str(v))

    totals = con.execute("SELECT COUNT(*) n, COALESCE(SUM(opted_in), 0) o FROM leads").fetchone()
    role_counts = con.execute("SELECT role, COUNT(*) n, COALESCE(SUM(opted_in), 0) o FROM leads GROUP BY role").fetchall()
    status_counts = con.execute("SELECT status, COUNT(*) n FROM leads GROUP BY status").fetchall()
    role_summary = " | ".join(f"{e(c['role'])}: {c['n']} ({c['o']} opted in)" for c in role_counts) or "No leads yet"
    status_summary = " | ".join(f"{e(c['status'])}: {c['n']}" for c in status_counts)

    current_qs = _filter_qs({"role": role, "status": status, "opted_in": opted_in, "q": q_text})
    current_url = "/" + current_qs

    def opts(choices, selected, blank_label):
        out = [f"<option value=''>{e(blank_label)}</option>"]
        for c in choices:
            sel = " selected" if c == selected else ""
            out.append(f"<option value='{e(c)}'{sel}>{e(c)}</option>")
        return "".join(out)

    rows_html = []
    for r in query(con, role=role, status=status, opted_in=opted_in, q=q_text):
        status_opts = "".join(
            f"<option{' selected' if s == r['status'] else ''}>{e(s)}</option>" for s in db.STATUSES
        )
        site = r["website"] or ""
        site_html = (
            f"<a href='{e(site)}' target='_blank' rel='noopener'>{e(site)}</a>"
            if site.startswith(("http://", "https://"))
            else e(site)
        )
        rows_html.append(
            f"<tr><td>{e(r['role'])}</td><td>{e(r['name'])}</td><td>{e(r['email'])}</td>"
            f"<td>{e(r['phone'])}</td><td>{site_html}</td><td>{e(r['detail'])}</td>"
            f"<td>{e(r['source'])}</td><td>{'yes' if r['opted_in'] else 'no'}</td>"
            f"<td><form method=post action=/status class=inline>"
            f"<input type=hidden name=csrf value={CSRF}>"
            f"<input type=hidden name=id value={r['id']}>"
            f"<input type=hidden name=next value='{e(current_url)}'>"
            f"<select name=status>{status_opts}</select><button>Save</button></form></td></tr>"
        )

    notice_html = f"<p class=notice>{e(notice)}</p>" if notice else ""
    optin_opts = (
        f"<option value=''>All opt-in</option>"
        f"<option value='1'{' selected' if opted_in == '1' else ''}>Opted in</option>"
        f"<option value='0'{' selected' if opted_in == '0' else ''}>Not opted in</option>"
    )
    add_roles = "".join(f"<option value='{e(x)}'>{e(x)}</option>" for x in db.ROLES)

    return (
        "<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
        "<title>VartaLang Leads</title><style>"
        "body{font-family:system-ui,sans-serif;margin:20px;color:#1f2937}"
        "h1{margin:0 0 8px}p.meta{margin:4px 0;color:#4b5563;font-size:14px}"
        ".bar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:14px 0}"
        "input,select,button{padding:6px 8px;font-size:14px}"
        "table{border-collapse:collapse;width:100%;font-size:14px}"
        "td,th{border:1px solid #d1d5db;padding:6px 8px;text-align:left;vertical-align:top}"
        "th{background:#f3f4f6}form.inline{display:flex;gap:4px}"
        ".notice{background:#ecfdf5;border:1px solid #6ee7b7;padding:8px 12px;border-radius:4px}"
        "details{margin:12px 0;padding:8px 12px;border:1px solid #d1d5db;border-radius:4px;background:#f9fafb}"
        "details form{display:flex;flex-wrap:wrap;gap:8px;margin-top:8px}"
        "</style><h1>VartaLang Leads</h1>"
        f"<p class=meta>Total: {totals['n']} ({totals['o']} opted in) — {role_summary}</p>"
        f"{'<p class=meta>Pipeline: ' + status_summary + '</p>' if status_summary else ''}"
        f"{notice_html}"
        "<form method=get action=/ class=bar>"
        f"<input name=q placeholder='Search name, email, phone, detail...' value='{e(q_text)}'>"
        f"<select name=role>{opts(db.ROLES, role, 'All roles')}</select>"
        f"<select name=status>{opts(db.STATUSES, status, 'All statuses')}</select>"
        f"<select name=opted_in>{optin_opts}</select>"
        "<button type=submit>Filter</button>"
        "<a href=/>Reset</a> | "
        f"<a href='/export.csv{e(current_qs)}'>Export CSV</a>"
        "</form>"
        "<details><summary>+ Add Lead Manually</summary>"
        "<form method=post action=/add>"
        f"<input type=hidden name=csrf value={CSRF}>"
        f"<input type=hidden name=next value='{e(current_url)}'>"
        f"<select name=role>{add_roles}</select>"
        "<input name=name placeholder='Name / Company'>"
        "<input name=email placeholder='Email'>"
        "<input name=phone placeholder='Phone (10-digit or +91...)'>"
        "<input name=website placeholder='Website'>"
        "<input name=detail placeholder='Language / Role detail'>"
        "<input name=source placeholder='Source' value=manual>"
        "<button type=submit>Add Lead</button>"
        "</form></details>"
        "<div style=overflow-x:auto><table>"
        "<tr><th>Role<th>Name<th>Email<th>Phone<th>Website<th>Detail<th>Source<th>Opt-in<th>Status</tr>"
        f"{''.join(rows_html) or '<tr><td colspan=9>No matching leads.</td></tr>'}"
        "</table></div>"
    )

class Handler(BaseHTTPRequestHandler):
    """HTTP handler for the dashboard, CSV export, healthcheck, and WhatsApp webhook."""

    def out(self, code, body="", ctype="text/plain", extra=()):
        data = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def authed(self):
        pw = os.getenv("DASHBOARD_PASSWORD")
        want = "Basic " + base64.b64encode(f"admin:{pw}".encode()).decode()
        if pw and hmac.compare_digest(self.headers.get("Authorization", "").encode(), want.encode()):
            return True
        self.out(401, "Login required", extra=[("WWW-Authenticate", 'Basic realm="leads"')])
        return False

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if 0 <= n <= 1_000_000 else b""

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path == "/health":
            return self.out(200, "ok")
        if u.path == "/webhook":
            token = os.getenv("WA_VERIFY_TOKEN")
            if token and q.get("hub.mode") == "subscribe" and q.get("hub.verify_token") == token:
                return self.out(200, q.get("hub.challenge", ""))
            return self.out(403, "forbidden")
        if not self.authed():
            return
        filters = {k: q.get(k, "") for k in ("role", "status", "opted_in", "q")}
        con = db.connect()
        try:
            if u.path == "/":
                notices = {
                    "added": "Lead added.",
                    "duplicate": "Lead skipped (duplicate or missing valid email/phone).",
                    "updated": "Status updated.",
                }
                return self.out(200, dashboard(con, filters, notices.get(q.get("msg", ""), "")), "text/html")
            if u.path == "/export.csv":
                return self.out(200, to_csv(query(con, **filters)), "text/csv",
                                [("Content-Disposition", "attachment; filename=leads.csv")])
            self.out(404, "not found")
        finally:
            con.close()

    def do_POST(self):
        raw = self.body()
        if self.path == "/webhook":
            secret = os.getenv("WA_APP_SECRET", "")
            sig = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
            if not secret or not hmac.compare_digest(sig.encode(), self.headers.get("X-Hub-Signature-256", "").encode()):
                return self.out(403, "bad signature")
            con = db.connect()
            try:
                bot.handle_webhook(con, json.loads(raw))
            finally:
                con.close()
            return self.out(200, "ok")
        if self.path not in ("/status", "/add"):
            return self.out(404, "not found")
        if not self.authed():
            return
        f = {k: v[0] for k, v in parse_qs(raw.decode("utf-8", "replace")).items()}
        if f.get("csrf") != CSRF:
            return self.out(400, "bad request; reload the page")
        next_url = _safe_next(f.get("next"))
        sep = "&" if "?" in next_url else "?"
        con = db.connect()
        try:
            if self.path == "/status":
                if f.get("status") not in db.STATUSES:
                    return self.out(400, "bad request; reload the page")
                db.update_status(con, f.get("id"), f["status"])
                return self.out(303, extra=[("Location", f"{next_url}{sep}msg=updated")])
            added = db.add_lead(
                con,
                source=(f.get("source") or "manual").strip() or "manual",
                role=f.get("role", "unknown"),
                name=f.get("name", ""),
                email=f.get("email", ""),
                phone=f.get("phone", ""),
                website=f.get("website", ""),
                detail=f.get("detail", ""),
            )
            return self.out(303, extra=[("Location", f"{next_url}{sep}msg={'added' if added else 'duplicate'}")])
        finally:
            con.close()

def import_csv(con, path, source):
    """Import leads from a CSV file into SQLite, returning count of new leads added."""
    with open(path, newline="", encoding="utf-8-sig") as f:
        keys = ("role", "name", "email", "phone", "website", "detail")
        return sum(db.add_lead(con, source, **{k: row.get(k) or "" for k in keys}) for row in csv.DictReader(f))

def broadcast(con, template, role=None, send=bot.send_template, delay=1.0, dry_run=False):
    """Send an approved template to opted-in leads not yet sent `template`, optionally filtered by role."""
    if role is not None and role not in db.ROLES:
        raise ValueError(f"Unknown role: {role}")
    targets = db.broadcast_targets(con, template, role=role)
    if dry_run:
        return len(targets)
    sent = 0
    for r in targets:
        try:
            send(r["phone"], template)
            db.record_broadcast(con, r["id"], template)
            sent += 1
        except Exception as e:
            print("failed:", r["phone"], e)
        if delay:
            time.sleep(delay)
    return sent

def main(args):
    """CLI entrypoint for serve, scan, import, and broadcast commands."""
    load_env()
    cmd = args[0] if args else ""
    if cmd == "serve":
        port = int(os.getenv("PORT", "8000"))
        print(f"http://localhost:{port}  (user: admin)")
        ThreadingHTTPServer((os.getenv("HOST", "127.0.0.1"), port), Handler).serve_forever()
    elif cmd == "scan" and len(args) == 2:
        con = db.connect()
        try:
            with open(args[1], encoding="utf-8") as f:
                for site in f:
                    if site.strip() and not site.strip().startswith("#"):
                        print(site.strip(), "new leads:", scraper.scan(site.strip(), con))
        finally:
            con.close()
    elif cmd == "import" and len(args) == 3:
        con = db.connect()
        try:
            print("imported:", import_csv(con, args[1], args[2]))
        finally:
            con.close()
    elif cmd == "broadcast" and len(args) >= 2:
        dry_run = "--dry-run" in args[2:]
        pos = [a for a in args[2:] if a != "--dry-run"]
        if len(pos) > 1 or (pos and pos[0] not in db.ROLES):
            print(__doc__)
            return
        role = pos[0] if pos else None
        con = db.connect()
        try:
            n = broadcast(con, args[1], role=role, dry_run=dry_run)
            print("would send:" if dry_run else "sent:", n)
        finally:
            con.close()
    else:
        print(__doc__)

if __name__ == "__main__":
    main(sys.argv[1:])
