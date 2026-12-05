"""WhatsApp conversation flow and Meta Cloud API calls."""
import json, os, urllib.request

MENU = ("Namaste! Welcome to VartaLang.\nReply with a number:\n1. I want to learn a language\n"
        "2. I want to teach\n3. I hire language professionals\n(Send STOP any time to stop updates.)")
CHOICES = {"1": "learner", "2": "educator", "3": "company"}
DETAIL = {"learner": "Which language do you want to learn?",
          "educator": "Which language do you teach?",
          "company": "Which language role are you hiring for?"}
CONSENT = "May VartaLang send you updates and offers on WhatsApp? Reply YES or NO."

def reply(con, phone, text):
    """Advance one person's conversation and return the reply text."""
    text = (text or "").strip()[:500]
    low = text.lower()
    con.execute("INSERT OR IGNORE INTO leads(phone,role,source) VALUES(?,'unknown','whatsapp')", (phone,))
    lead = con.execute("SELECT * FROM leads WHERE phone=?", (phone,)).fetchone()
    def update(**kw):
        cols = ",".join(f"{k}=?" for k in kw)
        con.execute(f"UPDATE leads SET {cols} WHERE id=?", (*kw.values(), lead["id"]))
        con.commit()
    state = lead["bot_state"]
    if low in ("stop", "unsubscribe"):
        update(opted_in=0, opted_in_at=None, bot_state="done")
        return "Done. You will not receive further updates. Send MENU to start again."
    if low in ("menu", "hi", "hello", "namaste", "start") or not state:
        update(bot_state="role")
        return MENU
    if state == "role":
        if text not in CHOICES:
            return "Please reply 1, 2 or 3."
        update(role=CHOICES[text], bot_state="name")
        return "Your company name and your name?" if text == "3" else "What is your name?"
    if state == "name" and text:
        update(name=text, bot_state="detail")
        return DETAIL.get(lead["role"], "Which language or role are you interested in?")
    if state == "detail" and text:
        update(detail=text, bot_state="consent")
        return CONSENT
    if state == "consent":
        if low in ("yes", "y", "haan"):
            con.execute("UPDATE leads SET opted_in_at=CURRENT_TIMESTAMP WHERE id=?", (lead["id"],))
            update(opted_in=1, bot_state="done")
            return "Thank you! We will keep you posted. Courses: https://learn.vartalang.in/learn"
        if low in ("no", "n", "nahi"):
            update(opted_in=0, opted_in_at=None, bot_state="done")
            return "No problem. Courses: https://learn.vartalang.in/learn"
        return CONSENT
    if state in ("name", "detail"):
        return "Please send your answer as a text message."
    return "Thanks for your message. Send MENU to start again, or write to support@cosmoindiaprakashan.in"

def api_send(payload):
    url = "https://graph.facebook.com/{}/{}/messages".format(
        os.environ["WA_API_VERSION"], os.environ["WA_PHONE_ID"])
    req = urllib.request.Request(url, data=json.dumps({"messaging_product": "whatsapp", **payload}).encode(),
        headers={"Authorization": "Bearer " + os.environ["WA_TOKEN"], "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r)

def send_text(phone, body):
    return api_send({"to": phone, "type": "text", "text": {"body": body}})

def send_template(phone, name, lang="en"):
    return api_send({"to": phone, "type": "template", "template": {"name": name, "language": {"code": lang}}})

def handle_webhook(con, data, send=send_text):
    """Process incoming WhatsApp webhook events, deduplicating by message ID."""
    for entry in data.get("entry", []):
        for change in entry.get("changes", []):
            for msg in change.get("value", {}).get("messages", []):
                msg_id, sender = msg.get("id"), msg.get("from")
                if not msg_id or not sender:
                    continue
                if con.execute("SELECT 1 FROM seen WHERE message_id=?", (msg_id,)).fetchone():
                    continue    # Meta can deliver the same message twice
                con.execute("INSERT INTO seen VALUES(?)", (msg_id,))
                con.commit()
                answer = reply(con, sender, msg.get("text", {}).get("body", ""))
                try:
                    send(sender, answer)
                except Exception as e:
                    print("send failed:", e)
