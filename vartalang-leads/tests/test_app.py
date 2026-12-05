import base64, hashlib, hmac, http.client, json, os, sys, tempfile, threading, unittest, urllib.error, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlencode
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app, bot, db, scraper

PAGES = {"/robots.txt": "User-agent: *\nDisallow: /about",
         "/": "<title>Acme</title><a href='/contact'>c</a><a href='/about'>a</a>",
         "/contact": "<a href='mailto:HR@acme.test'>mail</a> ravi.kumar@acme.test",
         "/about": "sales@acme.test"}

class Site(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        self.send_response(200 if self.path in PAGES else 404)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(PAGES.get(self.path, "").encode())

def start(handler):
    s = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s, f"http://127.0.0.1:{s.server_address[1]}"

class Tests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        os.environ.update(DB_PATH=os.path.join(self.dir.name, "t.db"), DASHBOARD_PASSWORD="pw",
                          WA_APP_SECRET="s", WA_VERIFY_TOKEN="v")
        self.con = db.connect()

    def tearDown(self):
        self.con.close(); self.dir.cleanup()

    def row(self):
        return self.con.execute("SELECT * FROM leads").fetchone()

    def test_dedupe_and_no_auto_optin(self):
        self.assertTrue(db.add_lead(self.con, "x", phone="98765 43210"))
        self.assertFalse(db.add_lead(self.con, "x", phone="+91 9876543210"))
        self.assertFalse(db.add_lead(self.con, "x", name="no contact"))
        self.assertEqual(self.row()["opted_in"], 0)

    def test_bot_flow_optin_and_stop(self):
        for t in ("hi", "3", "Acme, Asha", "Hindi translator", "yes"):
            bot.reply(self.con, "919999999999", t)
        r = self.row()
        self.assertEqual((r["role"], r["detail"], r["opted_in"]), ("company", "Hindi translator", 1))
        sent = []
        app.broadcast(self.con, "t", send=lambda p, n: sent.append(p), delay=0)
        bot.reply(self.con, "919999999999", "STOP")
        app.broadcast(self.con, "t", send=lambda p, n: sent.append(p), delay=0)
        self.assertEqual(len(sent), 1)

    def test_learner_and_educator_bot_paths(self):
        # Learner path: opt in
        self.assertEqual(bot.reply(self.con, "919111111111", "hi"), bot.MENU)
        self.assertEqual(bot.reply(self.con, "919111111111", "9"), "Please reply 1, 2 or 3.")
        self.assertEqual(bot.reply(self.con, "919111111111", "1"), "What is your name?")
        self.assertEqual(bot.reply(self.con, "919111111111", ""), "Please send your answer as a text message.")
        self.assertEqual(bot.reply(self.con, "919111111111", "Priya"), bot.DETAIL["learner"])
        self.assertEqual(bot.reply(self.con, "919111111111", "Tamil"), bot.CONSENT)
        res = bot.reply(self.con, "919111111111", "yes")
        self.assertIn("https://learn.vartalang.in/learn", res)
        learner = self.con.execute("SELECT * FROM leads WHERE phone='919111111111'").fetchone()
        self.assertEqual((learner["role"], learner["name"], learner["detail"], learner["opted_in"]),
                         ("learner", "Priya", "Tamil", 1))
        self.assertIsNotNone(learner["opted_in_at"])

        # Educator path: opt out
        self.assertEqual(bot.reply(self.con, "919222222222", "namaste"), bot.MENU)
        self.assertEqual(bot.reply(self.con, "919222222222", "2"), "What is your name?")
        self.assertEqual(bot.reply(self.con, "919222222222", "Arjun"), bot.DETAIL["educator"])
        self.assertEqual(bot.reply(self.con, "919222222222", "Marathi"), bot.CONSENT)
        res2 = bot.reply(self.con, "919222222222", "no")
        self.assertIn("https://learn.vartalang.in/learn", res2)
        educator = self.con.execute("SELECT * FROM leads WHERE phone='919222222222'").fetchone()
        self.assertEqual((educator["role"], educator["name"], educator["detail"], educator["opted_in"]),
                         ("educator", "Arjun", "Marathi", 0))
        self.assertIsNone(educator["opted_in_at"])

        # Re-running MENU and replying NO revokes prior opt-in and clears opted_in_at
        for t in ("MENU", "1", "Priya", "Hindi", "no"):
            bot.reply(self.con, "919111111111", t)
        learner_after = self.con.execute("SELECT * FROM leads WHERE phone='919111111111'").fetchone()
        self.assertEqual(learner_after["opted_in"], 0)
        self.assertIsNone(learner_after["opted_in_at"])

    def test_targeted_and_idempotent_broadcast(self):
        for phone, choice, name, detail, ans in (
            ("919000000001", "1", "L1", "Tamil", "yes"),
            ("919000000002", "2", "E1", "Bengali", "yes"),
            ("919000000003", "3", "C1", "Kannada", "yes"),
            ("919000000004", "1", "L2", "Urdu", "no"),
        ):
            for t in ("hi", choice, name, detail, ans):
                bot.reply(self.con, phone, t)

        sent = []
        # Dry run reports count without sending or recording
        self.assertEqual(app.broadcast(self.con, "camp_a", role="learner",
                                       send=lambda p, n: sent.append((p, n)), delay=0, dry_run=True), 1)
        self.assertEqual(sent, [])

        # Targeted learner broadcast sends once, second run skips already-sent
        self.assertEqual(app.broadcast(self.con, "camp_a", role="learner",
                                       send=lambda p, n: sent.append((p, n)), delay=0), 1)
        self.assertEqual(sent, [("919000000001", "camp_a")])
        self.assertEqual(app.broadcast(self.con, "camp_a", role="learner",
                                       send=lambda p, n: sent.append((p, n)), delay=0), 0)

        # Broadcasting same template across all roles sends only to remaining opted-in leads
        self.assertEqual(app.broadcast(self.con, "camp_a",
                                       send=lambda p, n: sent.append((p, n)), delay=0), 2)
        self.assertEqual({p for p, _ in sent}, {"919000000001", "919000000002", "919000000003"})

        # A new template sends to all 3 opted-in leads
        sent_b = []
        self.assertEqual(app.broadcast(self.con, "camp_b",
                                       send=lambda p, n: sent_b.append((p, n)), delay=0), 3)
        with self.assertRaises(ValueError):
            app.broadcast(self.con, "camp_b", role="invalid", delay=0)

    def test_import_csv_and_query_filters(self):
        csv_path = os.path.join(self.dir.name, "leads.csv")
        with open(csv_path, "w", encoding="utf-8", newline="") as f:
            f.write("role,name,email,phone,website,detail\n")
            f.write("company,LangCo,info@langco.test,9876543210,https://langco.test,=SUM(A1)\n")
            f.write("company,DupCo,,+91 9876543210,,Hindi\n")
            f.write("educator,Meera,meera@edu.test,,,100% fluent_speaker\n")
            f.write("learner,NoContact,,,,Tamil\n")
        self.assertEqual(app.import_csv(self.con, csv_path, "sheet_dec"), 2)

        rows = db.query_leads(self.con)
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(r["opted_in"] == 0 for r in rows))
        self.assertEqual(len(db.query_leads(self.con, role="company")), 1)
        self.assertEqual(len(db.query_leads(self.con, opted_in="1")), 0)
        self.assertEqual(len(db.query_leads(self.con, q="100% fluent_")), 1)

        exported = app.to_csv(rows)
        self.assertIn("'=SUM(A1)", exported)
        self.assertIn("919876543210", exported)

    def test_duplicate_webhook(self):
        data = {"entry": [{"changes": [{"value": {"messages": [
            {"id": "m1", "from": "919999999999", "text": {"body": "hi"}}]}}]}]}
        sent = []
        for _ in range(2):
            bot.handle_webhook(self.con, data, send=lambda p, b: sent.append(b))
        self.assertEqual(sent, [bot.MENU])

    def test_scraper(self):
        s, url = start(Site)
        scraper.scan(url, self.con, delay=0)
        s.shutdown(); s.server_close()
        emails = [r["email"] for r in self.con.execute("SELECT email FROM leads")]
        self.assertEqual(emails, ["hr@acme.test"])  # no personal or robots-blocked address

    def test_server_security_and_dashboard(self):
        app.Handler.log_message = lambda *a: None
        s, url = start(app.Handler)
        port = s.server_address[1]

        def req(method, path, data=b"", headers=None):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c.request(method, path, body=data, headers=headers or {})
            r = c.getresponse()
            body = r.read().decode("utf-8", "replace")
            loc = r.getheader("Location")
            c.close()
            return r.status, body, loc

        auth = {"Authorization": "Basic " + base64.b64encode(b"admin:pw").decode()}
        form_headers = {**auth, "Content-Type": "application/x-www-form-urlencoded"}
        body = json.dumps({"entry": []}).encode()
        good = "sha256=" + hmac.new(b"s", body, hashlib.sha256).hexdigest()

        self.assertEqual(req("GET", "/health")[0], 200)
        self.assertEqual(req("GET", "/")[0], 401)
        self.assertEqual(req("GET", "/", headers=auth)[0], 200)
        self.assertEqual(req("GET", "/export.csv", headers=auth)[0], 200)
        self.assertEqual(req("POST", "/webhook", body)[0], 403)
        self.assertEqual(req("POST", "/webhook", body, {"X-Hub-Signature-256": good})[0], 200)
        self.assertEqual(req("GET", "/webhook?hub.mode=subscribe&hub.verify_token=v&hub.challenge=1")[0], 200)
        self.assertEqual(req("POST", "/status", b"id=1&status=won", form_headers)[0], 400)

        # Add lead via dashboard POST /add with valid CSRF
        add_payload = urlencode({
            "csrf": app.CSRF,
            "role": "educator",
            "name": "Kavita",
            "email": "kavita@example.org",
            "phone": "9876501234",
            "detail": "Sanskrit",
            "source": "referral",
            "next": "/?role=educator",
        }).encode()
        status, _, loc = req("POST", "/add", add_payload, form_headers)
        self.assertEqual(status, 303)
        self.assertEqual(loc, "/?role=educator&msg=added")

        lead = self.con.execute("SELECT * FROM leads WHERE email='kavita@example.org'").fetchone()
        self.assertIsNotNone(lead)
        self.assertEqual((lead["role"], lead["phone"], lead["status"]), ("educator", "919876501234", "new"))

        # Update status via POST /status with valid CSRF
        status_payload = urlencode({
            "csrf": app.CSRF,
            "id": str(lead["id"]),
            "status": "pilot",
            "next": "/?role=educator",
        }).encode()
        st_code, _, st_loc = req("POST", "/status", status_payload, form_headers)
        self.assertEqual(st_code, 303)
        self.assertEqual(st_loc, "/?role=educator&msg=updated")
        updated = self.con.execute("SELECT status FROM leads WHERE id=?", (lead["id"],)).fetchone()
        self.assertEqual(updated["status"], "pilot")

        # Filter dashboard and CSV export
        st_dash, html_body, _ = req("GET", "/?role=educator&status=pilot&q=Kavita", headers=auth)
        self.assertEqual(st_dash, 200)
        self.assertIn("Kavita", html_body)
        st_csv, csv_body, _ = req("GET", "/export.csv?role=educator&status=pilot", headers=auth)
        self.assertEqual(st_csv, 200)
        self.assertIn("kavita@example.org", csv_body)
        self.assertEqual(req("GET", "/missing", headers=auth)[0], 404)
        self.assertEqual(req("POST", "/missing", b"", auth)[0], 404)

        s.shutdown(); s.server_close()

if __name__ == "__main__":
    unittest.main()
