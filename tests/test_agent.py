import unittest
import sqlite3
from datetime import datetime, timezone, timedelta
from agent.alerts import extract
from agent.triage import evaluate, ingest, WEIGHTS

class AlertsTests(unittest.TestCase):
    def test_hh_duplicate_and_tracking(self):
        body = "[Менеджер проектов](https://hh.ru/vacancy/123?email_hash=private)\n[Посмотреть вакансию](https://hh.ru/vacancy/123?utm_source=email)"
        jobs = extract("Вакансии по подписке", body)
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["url"], "https://hh.ru/vacancy/123")
        self.assertIn("Project Management", jobs[0]["role_candidates"])
        self.assertIsNone(jobs[0]["active"])
    def test_linkedin_logo(self):
        url = "https://www.linkedin.com/comm/jobs/view/123/?otpToken=secret"
        jobs = extract("Job alert", f"[Employer]({url}) [Strategy Manager\nEmployer · London]({url})")
        self.assertEqual(jobs[0]["title"], "Strategy Manager")
        self.assertEqual(jobs[0]["url"], "https://www.linkedin.com/jobs/view/123")
    def test_untrusted_domain(self):
        self.assertEqual(extract("Job alert", "[Project Manager](https://hh.ru.evil.example/vacancy/123)"), [])
    def test_recruiter_reply(self):
        self.assertEqual(extract("Вам написали по вакансии", "[Project Manager](https://hh.ru/vacancy/123)"), [])

class TriageTests(unittest.TestCase):
    def job(self, **kw):
        return dict(dict(source="hh", id="123", url="https://hh.ru/vacancy/123",
            role="Project Management", employer="Example", priority=False,
            active=True, hard_requirements="passed",
            published_at=datetime.now(timezone.utc).isoformat(),
            scores={k:80 for k in WEIGHTS}), **kw)
    def test_boundary(self):
        self.assertEqual(evaluate(self.job()), (80, "prepare_only"))
    def test_priority(self):
        self.assertEqual(evaluate(self.job(employer="Google"))[1], "needs_review")
    def test_unknown(self):
        self.assertEqual(evaluate(self.job(active=None))[1], "needs_review")
    def test_stale(self):
        self.assertEqual(evaluate(self.job(published_at=(datetime.now(timezone.utc)-timedelta(days=15)).isoformat()))[1], "skip_date")
    def test_failed_requirement(self):
        self.assertEqual(evaluate(self.job(hard_requirements="failed"))[1], "skip_requirements")
    def test_duplicate(self):
        with sqlite3.connect(":memory:") as db:
            result = ingest(db, [self.job(), self.job()])
            self.assertEqual(result[1]["status"], "duplicate")

if __name__ == "__main__":
    unittest.main()
