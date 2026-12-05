import os, re, sqlite3

ROLES = ("company", "educator", "learner", "unknown")
STATUSES = ("new", "contacted", "replied", "pilot", "won", "lost")

def connect(path=None):
    """Open SQLite connection and ensure schema tables exist."""
    con = sqlite3.connect(path or os.getenv("DB_PATH", "leads.db"), timeout=10)
    con.row_factory = sqlite3.Row
    con.executescript("""
    CREATE TABLE IF NOT EXISTS leads(
      id INTEGER PRIMARY KEY, role TEXT, name TEXT DEFAULT '', email TEXT UNIQUE,
      phone TEXT UNIQUE, website TEXT DEFAULT '', detail TEXT DEFAULT '',
      source TEXT NOT NULL, status TEXT DEFAULT 'new', opted_in INTEGER DEFAULT 0,
      opted_in_at TEXT, bot_state TEXT DEFAULT '', created TEXT DEFAULT CURRENT_TIMESTAMP);
    CREATE TABLE IF NOT EXISTS seen(message_id TEXT PRIMARY KEY);
    CREATE TABLE IF NOT EXISTS broadcasts(
      lead_id INTEGER NOT NULL,
      template TEXT NOT NULL,
      sent_at TEXT DEFAULT CURRENT_TIMESTAMP,
      PRIMARY KEY(lead_id, template));
    """)
    return con

def clean_phone(p):
    """Normalize a phone string to 11-15 digits (defaults 10-digit numbers to India +91)."""
    d = re.sub(r"\D", "", p or "")
    if len(d) == 10:            # assume an Indian mobile number
        d = "91" + d
    return d if 11 <= len(d) <= 15 else None

def clean_email(e):
    """Validate and lowercase an email address, or return None."""
    e = (e or "").strip().lower()
    return e if re.fullmatch(r"[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}", e) else None

def add_lead(con, source, role="unknown", name="", email="", phone="", website="", detail=""):
    """Insert a lead. Returns False for duplicates and rows with no usable contact.
    Never sets opted_in: only the person can do that, through the bot."""
    email, phone = clean_email(email), clean_phone(phone)
    if not (email or phone):
        return False
    role = (role or "").strip().lower()
    cur = con.execute(
        "INSERT OR IGNORE INTO leads(role,name,email,phone,website,detail,source) VALUES(?,?,?,?,?,?,?)",
        (role if role in ROLES else "unknown", (name or "").strip(), email, phone,
         (website or "").strip(), (detail or "").strip(), source))
    con.commit()
    return cur.rowcount == 1

def query_leads(con, role="", status="", opted_in="", q=""):
    """Return leads matching optional role, status, opt-in, and text search filters."""
    where, params = [], []
    if role in ROLES:
        where.append("role=?")
        params.append(role)
    if status in STATUSES:
        where.append("status=?")
        params.append(status)
    if opted_in in ("0", "1"):
        where.append("opted_in=?")
        params.append(int(opted_in))
    q = (q or "").strip()
    if q:
        escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pat = f"%{escaped}%"
        cols = ("name", "email", "phone", "website", "detail", "source")
        where.append("(" + " OR ".join(f"{c} LIKE ? ESCAPE '\\'" for c in cols) + ")")
        params.extend([pat] * len(cols))
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    return con.execute(f"SELECT * FROM leads{clause} ORDER BY id DESC", params).fetchall()

def update_status(con, lead_id, status):
    """Update a lead's pipeline status. Returns True if a row was updated."""
    if status not in STATUSES:
        return False
    cur = con.execute("UPDATE leads SET status=? WHERE id=?", (status, lead_id))
    con.commit()
    return cur.rowcount == 1

def broadcast_targets(con, template, role=None):
    """Return opted-in leads with a phone who have not yet received `template`."""
    where = [
        "l.opted_in=1",
        "l.phone IS NOT NULL",
        "l.phone != ''",
        "NOT EXISTS (SELECT 1 FROM broadcasts b WHERE b.lead_id=l.id AND b.template=?)",
    ]
    params = [template]
    if role:
        if role not in ROLES:
            return []
        where.append("l.role=?")
        params.append(role)
    sql = f"SELECT l.id, l.phone, l.role FROM leads l WHERE {' AND '.join(where)} ORDER BY l.id"
    return con.execute(sql, params).fetchall()

def record_broadcast(con, lead_id, template):
    """Mark a template broadcast as sent to a lead to prevent duplicate sends."""
    con.execute("INSERT OR IGNORE INTO broadcasts(lead_id, template) VALUES(?, ?)", (lead_id, template))
    con.commit()
