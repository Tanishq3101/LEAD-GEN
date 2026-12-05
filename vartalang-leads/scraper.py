"""Collect role-based business emails (info@, hr@ ...) from company websites you list."""
import re, time, urllib.error, urllib.request, urllib.robotparser
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse
import db

AGENT = "VartaLangLeadBot/1.0"
ROLE_BOXES = {"info", "contact", "hello", "hr", "careers", "jobs", "hiring", "recruitment",
              "sales", "business", "partnerships", "vendors", "vendor", "enquiry", "enquiries",
              "inquiry", "support", "admin", "office", "talent", "freelancers", "linguists"}
HINTS = ("contact", "career", "join", "vendor", "about", "work-with", "freelance")

class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links, self.text, self.title, self._in_title = [], [], "", False
    def handle_starttag(self, tag, attrs):
        self._in_title = tag == "title"
        href = dict(attrs).get("href")
        if tag == "a" and href:
            self.links.append(href)
    def handle_endtag(self, tag):
        self._in_title = False
    def handle_data(self, data):
        if self._in_title:
            self.title += data
        self.text.append(data)

def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": AGENT})
    with urllib.request.urlopen(req, timeout=15) as r:
        if "html" not in r.headers.get("Content-Type", ""):
            return ""
        return r.read(1_000_000).decode("utf-8", "replace")

def robots_for(base):
    rp = urllib.robotparser.RobotFileParser()
    try:
        req = urllib.request.Request(urljoin(base, "/robots.txt"), headers={"User-Agent": AGENT})
        with urllib.request.urlopen(req, timeout=15) as r:
            rp.parse(r.read().decode("utf-8", "replace").splitlines())
    except urllib.error.HTTPError as e:
        if e.code == 404:
            rp.parse([])        # no robots.txt: allowed
        else:
            return None         # unclear: skip the site
    except Exception:
        return None
    return rp

def role_emails(page):
    blob = " ".join(page.text + [l[7:].split("?")[0] for l in page.links if l.lower().startswith("mailto:")])
    found = re.findall(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", blob)
    return {e.lower().rstrip(".") for e in found if e.split("@")[0].lower() in ROLE_BOXES}

def scan(site, con, delay=2.0, max_pages=5):
    if "://" not in site:
        site = "https://" + site
    if urlparse(site).scheme not in ("http", "https"):
        return 0
    rp = robots_for(site)
    if rp is None:
        print("skipped (robots.txt unreadable):", site)
        return 0
    queue, done, added, title = [site], set(), 0, ""
    while queue and len(done) < max_pages:
        url = queue.pop(0)
        if url in done or not rp.can_fetch(AGENT, url):
            continue
        done.add(url)
        try:
            page = Page()
            page.feed(fetch(url))
        except Exception as e:
            print("failed:", url, e)
            continue
        title = title or page.title.strip()
        for email in role_emails(page):
            added += db.add_lead(con, source=url, role="company", name=title, email=email, website=site)
        for link in page.links:
            nxt = urljoin(url, link).split("#")[0]
            if urlparse(nxt).netloc == urlparse(site).netloc and any(h in nxt.lower() for h in HINTS):
                queue.append(nxt)
        time.sleep(delay)
    return added
