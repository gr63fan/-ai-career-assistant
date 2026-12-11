import io
import json
import unittest
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit

from agent.applications import prepare, render_preview
from agent.hh import HeadHunter, HHError
from agent.triage import WEIGHTS


class FixtureStore:
    def __init__(self):
        self.data = {}

    def save(self, client_id, session):
        self.data[client_id] = json.dumps(session)

    def load(self, client_id):
        value = self.data.get(client_id)
        return json.loads(value) if value else None


class FixtureHTTP:
    def __init__(self):
        self.calls = []
        self.questionnaire = False

    def open(self, request, timeout):
        path = urlsplit(request.full_url).path
        method = request.get_method()
        self.calls.append((method, path, request.get_header("Authorization")))
        if (method, path) == ("POST", "/token"):
            assert parse_qs(request.data.decode()) == {
                "grant_type": ["refresh_token"], "refresh_token": ["fixture_refresh"],
            }
            data = dict(access_token="rotated", refresh_token="replacement", expires_in=600)
        elif (method, path) == ("GET", "/me"):
            data = {"is_applicant": True}
        elif (method, path) == ("GET", "/vacancies/123"):
            data = dict(archived=False, has_test=self.questionnaire,
                        suitable_resumes_url="https://example.invalid/never-follow")
        elif (method, path) == ("GET", "/vacancies/123/suitable_resumes"):
            assert parse_qs(urlsplit(request.full_url).query) == {"page": ["0"], "per_page": ["50"]}
            data = {"pages": 1, "items": [
                {"id": "test1", "title": "Project Management", "first_name": "Private fixture"},
                {"id": "test2", "title": "Other resume", "requires_completion": True},
            ]}
        else:
            raise AssertionError(f"Unexpected request {method} {path}")
        return io.BytesIO(json.dumps(data).encode())


class ApplicationTests(unittest.TestCase):
    def setUp(self):
        self.store = FixtureStore()
        self.store.save("fixture_app", {"access_token": "fixture_access",
                                       "refresh_token": "fixture_refresh", "expires_at": 200})
        self.http = FixtureHTTP()
        self.job = {
            "id": "123", "url": "https://hh.ru/vacancy/123?utm_source=fixture", "active": True,
            "role": "Project Management", "employer": "Example", "priority": False,
            "hard_requirements": "passed", "published_at": datetime.now(timezone.utc).isoformat(),
            "scores": dict.fromkeys(WEIGHTS, 80),
        }

    def client(self, now=100):
        return HeadHunter("fixture_app", "TestApp/1.0", self.store, opener=self.http, clock=lambda: now)

    def test_selects_suitable_resume_and_populates_isolated_preview(self):
        plan = prepare(self.job, {"cover_letter": "Sample letter",
                                  "answers": {"Question?": "<script>sample</script>"}}, self.client())
        self.assertEqual(plan["selected_resume_id"], "test1")
        self.assertEqual(plan["daily_application_limit"], 50)
        self.assertEqual(plan["vacancy_url"], "https://hh.ru/vacancy/123")
        self.assertEqual([call[:2] for call in self.http.calls], [
            ("GET", "/vacancies/123"), ("GET", "/vacancies/123/suitable_resumes"),
        ])
        self.assertNotIn("Private fixture", json.dumps(plan))
        html = render_preview(plan)
        self.assertIn("<option selected>Project Management</option>", html)
        self.assertIn("<textarea>Sample letter</textarea>", html)
        self.assertIn("&lt;script&gt;sample&lt;/script&gt;", html)
        self.assertNotIn("<form", html)
        self.assertNotIn("test1", html)

    def test_questionnaire_is_handed_off_without_api_writes(self):
        self.http.questionnaire = True
        plan = prepare(self.job, {"answers": {"Question?": "Draft response"}}, self.client())
        self.assertEqual(plan["manual_reason"], "employer_questionnaire")
        self.assertEqual(plan["answers"], {"Question?": "Draft response"})
        self.assertEqual([call[0] for call in self.http.calls], ["GET"])

    def test_unmatched_resume_requires_selection(self):
        plan = prepare(self.job, {"resume_title": "A different profile"}, self.client())
        self.assertIsNone(plan["selected_resume_id"])

    def test_reuses_session_and_rotates_expired_token(self):
        self.client().check_session()
        self.client(now=201).check_session()
        self.client(now=202).check_session()
        self.assertEqual(self.http.calls, [
            ("GET", "/me", "Bearer fixture_access"),
            ("POST", "/token", None),
            ("GET", "/me", "Bearer rotated"),
            ("GET", "/me", "Bearer rotated"),
        ])

    def test_linkedin_and_other_boards_are_manual_without_network_access(self):
        for url in ("https://www.linkedin.com/jobs/view/123?otpToken=fixture",
                    "https://jobs.lever.co/example/123?source=fixture"):
            with self.subTest(url=url):
                plan = prepare(dict(self.job, url=url), {}, self.client())
                self.assertEqual(plan["route"], "manual_handoff")
                self.assertEqual(plan["vacancy_url"], url.split("?")[0])
        self.assertFalse(self.http.calls)

    def test_preparation_gate_keeps_priority_and_low_fit_in_review(self):
        for override in ({"priority": True}, {"scores": dict.fromkeys(WEIGHTS, 79)}):
            self.assertEqual(prepare(dict(self.job, **override), {}, self.client())["status"], "needs_review")
        self.assertFalse(self.http.calls)

    def test_rejects_mismatched_ids_and_misleading_hosts(self):
        for url in ("https://hh.ru/vacancy/124", "https://linkedin.com.example.invalid/jobs/view/123",
                    "https://hh.ru@invalid.example/vacancy/123"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                prepare(dict(self.job, url=url), {}, self.client())
        with self.assertRaises(HHError):
            self.client().inspect_vacancy("../negotiations")
        self.assertFalse(self.http.calls)
