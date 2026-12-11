"""Prepare local application previews in hybrid mode. Submission is disabled."""

import argparse
import json
import os
import re
import sqlite3
import sys
from contextlib import contextmanager, closing
from getpass import getpass
from html import escape
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from agent.hh import CredentialStore, HeadHunter, HHError
from agent.triage import evaluate

DAILY_APPLICATION_LIMIT = 50
MANUAL_DOMAINS = (
    "linkedin.com", "indeed.com", "indeed.co.uk", "indeed.nl", "glassdoor.com",
    "wellfound.com", "welcometothejungle.com", "efinancialcareers.com", "gulftalent.com",
    "bayt.com", "naukrigulf.com", "career.habr.com", "getmatch.ru", "futuretoday.ru",
    "greenhouse.io", "lever.co", "ashbyhq.com",
)


def vacancy_destination(job):
    raw = job.get("url")
    if not isinstance(raw, str) or re.search(r"[\\\x00-\x20\x7f]", raw):
        raise ValueError("Expected a direct HTTPS vacancy URL.")
    url = urlsplit(raw)
    if url.scheme != "https" or not url.hostname or url.username or url.password or url.port not in (None, 443):
        raise ValueError("Expected a direct HTTPS vacancy URL.")
    host = url.hostname
    hh_id = re.fullmatch(r"/vacancy/([0-9]+)/?", url.path)
    if host in {"hh.ru", "www.hh.ru", "spb.hh.ru"} and hh_id and hh_id[1] == job.get("id"):
        return "hh", "https://hh.ru/vacancy/" + hh_id[1]
    if url.path and url.path != "/" and any(host == domain or host.endswith("." + domain) for domain in MANUAL_DOMAINS):
        return "manual", urlunsplit(("https", host, url.path, "", ""))
    raise ValueError("Unsupported vacancy URL or mismatched HH vacancy ID.")


def prepare(job, draft, hh=None):
    if not isinstance(job, dict) or not isinstance(draft, dict):
        raise ValueError("Expected reviewed vacancy and draft objects.")
    score, status = evaluate(job)
    if status != "prepare_only":
        return {"fit_score": score, "status": status}
    route, url = vacancy_destination(job)
    answers = draft.get("answers", {})
    letter = draft.get("cover_letter", "")
    role_cv = draft.get("resume_title", job["role"])
    if not isinstance(answers, dict) or any(not isinstance(value, str) for value in answers.values()):
        raise ValueError("Expected questionnaire answers as question-to-text pairs.")
    if not isinstance(letter, str) or not isinstance(role_cv, str) or not role_cv.strip():
        raise ValueError("Expected a resume title and a text cover letter.")
    result = {
        "mode": "hybrid", "status": "dry_run", "daily_application_limit": DAILY_APPLICATION_LIMIT,
        "fit_score": score, "role": job["role"], "vacancy_url": url, "route": "manual_handoff",
        "resume_title": role_cv, "cover_letter": letter, "answers": answers,
    }
    if route == "hh" and hh is not None:
        details = hh.inspect_vacancy(job["id"])
        if details.get("manual_reason"):
            result["manual_reason"] = details["manual_reason"]
            return result
        resumes = details["resumes"]
        matches = [item["id"] for item in resumes if item["title"].strip().casefold() == role_cv.strip().casefold()]
        result.update(
            route="hh_api_preview", available_resumes=resumes,
            selected_resume_id=matches[0] if len(matches) == 1 else None,
            letter_required=details["letter_required"],
        )
    return result


def render_preview(plan):
    if plan["status"] != "dry_run":
        raise ValueError("Only eligible drafts can be previewed.")
    resume = escape(plan["resume_title"])
    options = []
    selected = plan.get("selected_resume_id")
    if "available_resumes" in plan:
        options.append('<option value="">Select a resume</option>')
        for item in plan["available_resumes"]:
            choice = " selected" if item["id"] == selected else ""
            options.append(f'<option{choice}>{escape(item["title"])}</option>')
        resume_field = "<select>" + "".join(options) + "</select>"
    else:
        resume_field = f'<input value="{resume}">'
    fields = [
        f"<p><label>{escape(question)}<br><textarea>{escape(answer)}</textarea></label></p>"
        for question, answer in plan["answers"].items()
    ]
    letter = escape(plan["cover_letter"])
    return (
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; form-action \'none\'; base-uri \'none\'">'
        '<meta name="referrer" content="no-referrer"><title>Application preview</title>'
        f'<main><h1>Application preview</h1><p>{escape(plan["role"])} � Fit Score {plan["fit_score"]}%</p>'
        f'<p><label>Resume<br>{resume_field}</label></p>'
        f'<p><label>Cover letter<br><textarea>{letter}</textarea></label></p>'
        + "".join(fields) + "</main></html>"
    )


@contextmanager
def hh_client():
    client_id = os.environ.get("HH_CLIENT_ID")
    user_agent = os.environ.get("HH_USER_AGENT")
    if not client_id or not user_agent:
        raise HHError("Set HH_CLIENT_ID and HH_USER_AGENT for the registered application.")
    # Serialize reads and refreshes across CLI runs. The database holds no account data.
    state_dir = Path.home() / ".ai-career-assistant"
    state_dir.mkdir(mode=0o700, exist_ok=True)
    with closing(sqlite3.connect(state_dir / "hh-session-lock.sqlite", timeout=5)) as lock:
        lock.execute("BEGIN EXCLUSIVE")
        try:
            yield HeadHunter(client_id, user_agent, CredentialStore())
        finally:
            lock.rollback()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("authorize-hh")
    commands.add_parser("check-hh")
    preview = commands.add_parser("preview")
    preview.add_argument("input", type=Path, help="Local JSON with reviewed job and draft")
    preview.add_argument("--hh", action="store_true", help="Read suitable resumes using HH applicant OAuth")
    preview.add_argument("--html", action="store_true", help="Emit an offline HTML preview to stdout")
    args = parser.parse_args(argv)
    try:
        if args.command == "authorize-hh":
            with hh_client() as client:
                secret = os.environ.get("HH_CLIENT_SECRET") or getpass("HH OAuth client secret: ")
                if not secret:
                    raise HHError("The registered HH application's client secret is required.")
                client.authorize(secret)
            print("HH applicant authorization saved in the system credential store.")
        elif args.command == "check-hh":
            with hh_client() as client:
                client.check_session()
            print("Saved HH applicant session verified.")
        else:
            data = json.loads(args.input.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("Expected reviewed vacancy and draft objects.")
            plan = prepare(data.get("job"), data.get("draft", {}))
            if args.hh and plan.get("vacancy_url", "").startswith("https://hh.ru/vacancy/"):
                with hh_client() as client:
                    plan = prepare(data["job"], data.get("draft", {}), client)
            print(render_preview(plan) if args.html else json.dumps(plan, ensure_ascii=False, indent=2))
    except (HHError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (OSError, sqlite3.Error):
        print("Could not read the local draft or acquire the HH session lock.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
