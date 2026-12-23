"""Run with: python -m unittest discover -s scripts"""

import datetime as dt
import unittest
from urllib.parse import quote

from naukri_alerts import IST, parse_alert

LINK = (
    "https://www.naukri.com/job-listings-specialist-quality-engineering-"
    "mindtree-limited-chennai-5-to-8-years-181226501624"
)
OTHER = "https://www.naukri.com/job-listings-qa-lead-acme-pune-5-to-8-years-201226000001"

HTML = f"""<html><head><style>a {{ color: red }}</style></head><body>
<p>Hi there, jobs for you</p>
<a href="{LINK}?src=alert&sid=SECRET123"><b>Specialist - Quality Engineering</b></a>
<div>LTM</div><div>3.5</div><div>5 - 8 years</div><div>Chennai</div><div>1 day ago</div>
<a href="{LINK}?x=1">Apply</a>
<a href="https://mailer.example/r?u={quote(OTHER, safe='')}">QA Lead</a>
<div>Acme</div><div>Pune</div><div>call 9876543210 or hr@acme.com</div>
<p>You are receiving this mail at someone@gmail.com</p>
<a href="https://www.naukri.com/unsubscribe?t=abc">Unsubscribe</a>
</body></html>"""

SENT = dt.datetime(2026, 12, 23, 8, 0, tzinfo=IST)


class ParseAlert(unittest.TestCase):
    def test_reads_jobs_without_tracking_or_private_text(self):
        jobs, unreadable = parse_alert(HTML, SENT)
        self.assertEqual([j["url"] for j in jobs], [LINK, OTHER])
        first, second = jobs
        self.assertEqual(first["title"], "Specialist - Quality Engineering")
        self.assertEqual(first["company"], "LTM")
        self.assertEqual(first["location"], "Chennai")
        self.assertEqual(first["posted"], "2026-12-22")
        self.assertEqual(second["location"], "")
        everything = str(jobs)
        for private in ("SECRET123", "9876543210", "hr@acme.com", "someone@gmail.com"):
            self.assertNotIn(private, everything)
        self.assertEqual(unreadable, 1)

    def test_email_without_jobs(self):
        self.assertEqual(parse_alert("<p>Update your profile</p>", SENT), ([], 0))


if __name__ == "__main__":
    unittest.main()
