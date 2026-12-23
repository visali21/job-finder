"""Read Naukri job-alert emails from Gmail and write the jobs to a JSON file.

The mailbox is opened read-only. Only the title, company, location, date, a short
summary and the job link (without tracking parameters) are kept, because the
dashboard is public. Run logs show counts only, never email content.
"""

import datetime as dt
import email
import imaplib
import json
import os
import re
import sys
from email import policy
from email.utils import parseaddr, parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import unquote

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
LOOK_BACK_DAYS = 3
MAX_EMAILS = 40

JOB_LINK = re.compile(r"https?://(?:www\.)?naukri\.com/job-listings-[A-Za-z0-9._%-]+", re.I)
FOOTER = re.compile(
    r"unsubscribe|you are receiving|you received this|this e-?mail|download the|"
    r"view all|see all|manage (?:your )?alert|regards",
    re.I,
)
GENERIC_LINK_TEXT = re.compile(
    r"^(?:view|view job|view details|apply|apply now|apply on company site|know more|read more)?$", re.I
)
NOT_A_COMPANY = re.compile(r"^[\d.\s|()+-]*$|years?\b|yrs\b|reviews?\b|ago\b|^apply|^view|^posted", re.I)


class _Parts(HTMLParser):
    """Turn an email into a flat list of ("link", href, text) and ("text", "", text)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self._href = None
        self._link_text = []
        self._hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("style", "script"):
            self._hidden += 1
        elif tag == "a":
            self._close_link()
            self._href = dict(attrs).get("href") or ""

    def handle_endtag(self, tag):
        if tag in ("style", "script"):
            self._hidden = max(0, self._hidden - 1)
        elif tag == "a":
            self._close_link()

    def handle_data(self, data):
        text = " ".join(data.split())
        if not text or self._hidden:
            return
        if self._href is None:
            self.parts.append(("text", "", text))
        else:
            self._link_text.append(text)

    def _close_link(self):
        if self._href is not None:
            self.parts.append(("link", self._href, " ".join(self._link_text)))
        self._href, self._link_text = None, []


def job_link(href):
    """The plain Naukri job address inside a link (also inside a redirect), or None."""
    found = JOB_LINK.search(unquote(unquote(href)))
    return found.group(0) if found else None


def scrub(text):
    """Remove email addresses and phone numbers before anything is published."""
    text = re.sub(r"[\w.+-]+@[\w-]+\.[\w.-]+", "", text)
    text = re.sub(r"(?<!\d)(?:\+91[\s-]?)?\d{10}(?!\d)", "", text)
    return " ".join(text.split())


def posted_date(context, sent):
    """Use "3 days ago" style text when present, otherwise the day the alert was sent."""
    found = re.search(r"(\d+)\+?\s*days?\s+ago", context, re.I)
    days = int(found.group(1)) if found else 0
    return (sent.astimezone(IST).date() - dt.timedelta(days=days)).isoformat()


def place(url, context):
    slug = url.lower()
    if "chennai" in slug:
        return "Chennai"
    if re.search(r"\bremote\b|work from home", context, re.I):
        return "Remote"
    if re.search(r"\bchennai\b", context, re.I):
        return "Chennai"
    return ""


def parse_alert(html, sent):
    """Return (jobs, number of Naukri links that could not be read)."""
    parser = _Parts()
    parser.feed(html)
    parser.close()
    parser._close_link()

    jobs, current, unreadable = {}, None, 0
    for kind, href, text in parser.parts:
        url = job_link(href) if kind == "link" else None
        if url:
            job = jobs.setdefault(url, {"url": url, "title": "", "text": []})
            if not job["title"] and not GENERIC_LINK_TEXT.match(text.strip()):
                job["title"] = text.strip()
            current = job
            continue
        if kind == "link" and "naukri.com" in href.lower():
            unreadable += 1
        if FOOTER.search(text):
            current = None
        elif current is not None and text:
            current["text"].append(text)

    out = []
    for job in jobs.values():
        title = scrub(job["title"])[:150]
        if not title:
            continue
        context = scrub(" | ".join(job["text"]))
        company = next((t for t in job["text"][:4] if not NOT_A_COMPANY.search(t)), "")
        out.append(
            {
                "title": title,
                "company": scrub(company)[:60],
                "location": place(job["url"], context),
                "url": job["url"],
                "posted": posted_date(context, sent),
                "summary": context[:240],
            }
        )
    return out, unreadable


def read_mailbox(user, password):
    since = (dt.datetime.now(IST) - dt.timedelta(days=LOOK_BACK_DAYS)).strftime("%d-%b-%Y")
    jobs, emails, unreadable = {}, 0, 0
    with imaplib.IMAP4_SSL("imap.gmail.com", timeout=60) as box:
        box.login(user, password)
        box.select("INBOX", readonly=True)
        _, data = box.search(None, "SINCE", since, "FROM", '"naukri.com"')
        for number in data[0].split()[-MAX_EMAILS:]:
            _, fetched = box.fetch(number, "(BODY.PEEK[])")
            message = email.message_from_bytes(fetched[0][1], policy=policy.default)
            domain = parseaddr(str(message.get("From", "")))[1].rpartition("@")[2].lower()
            if domain != "naukri.com" and not domain.endswith(".naukri.com"):
                continue
            body = message.get_body(preferencelist=("html",))
            if body is None:
                continue
            sent = parsedate_to_datetime(str(message["Date"]))
            found, skipped = parse_alert(body.get_content(), sent)
            emails += 1
            unreadable += skipped
            for job in found:
                jobs[job["url"]] = job
    print(f"Naukri alerts: {emails} emails, {len(jobs)} jobs, {unreadable} other Naukri links ignored")
    return list(jobs.values())


def main():
    target = sys.argv[1]
    user = os.environ.get("NAUKRI_GMAIL_USER", "").strip()
    password = os.environ.get("NAUKRI_GMAIL_APP_PASSWORD", "").replace(" ", "")
    jobs = []
    if user and password:
        try:
            jobs = read_mailbox(user, password)
        except Exception as error:  # the message could contain the address, so print the type only
            print(f"::warning::Naukri alerts could not be read ({type(error).__name__})")
    else:
        print("Naukri alerts: not set up (add NAUKRI_GMAIL_USER and NAUKRI_GMAIL_APP_PASSWORD)")
    with open(target, "w", encoding="utf-8") as out:
        json.dump(jobs, out, ensure_ascii=False)


if __name__ == "__main__":
    main()
