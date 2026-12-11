# AI Career Assistant

The assistant extracts vacancy links from job alerts, triages reviewed vacancies, and prepares application previews. No command sends an application.

## Application preview

Hybrid mode prepares vacancies at Fit Score 80 or above after checking the role, posting age, active status, and mandatory requirements. Priority employers still go to review. The five tracks are Management Consulting, Strategy & Operations, Business Development & Partnerships, Product Management, and Project Management. The daily application ceiling is configured as 50 for a future sending workflow. This version does not count or control applications made manually on the job boards.

Save reviewed inputs under the ignored `private/` directory. The input is a JSON object with `job` (the same reviewed vacancy object used by `agent.triage`) and `draft`. The optional draft fields are `resume_title`, `cover_letter`, and `answers` (a mapping of question text to reviewed answer text). For example:

```json
{
  "job": {
    "source": "hh",
    "id": "123",
    "url": "https://hh.ru/vacancy/123",
    "role": "Project Management",
    "employer": "Example",
    "priority": false,
    "active": true,
    "hard_requirements": "passed",
    "published_at": "<verified ISO 8601 timestamp with timezone>",
    "scores": {"experience": 80, "skills": 80, "seniority": 80, "industry": 80, "education_languages": 80}
  },
  "draft": {
    "resume_title": "Project Manager",
    "cover_letter": "Draft cover letter.",
    "answers": {"What is your availability?": "Draft answer."}
  }
}
```

```sh
python -m agent.applications preview private/reviewed.json
python -m agent.applications preview private/reviewed.json --html > private/preview.html
```

Open the HTML file in a browser to inspect the prefilled draft. It has no submission control or external dependencies. For LinkedIn, the other supported job boards, and Greenhouse, Lever and Ashby, the JSON also returns a direct vacancy URL for manual use. On LinkedIn, account activity stays with the user's browser session. See [LinkedIn's automation policy](https://www.linkedin.com/help/linkedin/answer/a1341387/prohibited-software-and-extensions).

## HeadHunter applicant session

1. Register the application in the [HH developer console](https://dev.hh.ru/admin), with the exact callback `http://127.0.0.1:8765/oauth/callback`. This callback is for a browser and CLI on the same host. Follow the [HH API documentation](https://api.hh.ru/openapi/en/redoc) and use only the access granted to the registered application.
2. Install the optional dependency with `python -m pip install -r requirements-hh.txt`. The host needs Windows Credential Manager, macOS Keychain, or an available and unlocked Linux Secret Service. Set `HH_CLIENT_ID` and `HH_USER_AGENT` privately. Use an application name and developer contact in the user agent as requested by HH. Supply the client secret through the hidden prompt or an environment variable injected by your secret manager.
3. Run `python -m agent.applications authorize-hh` and sign in, complete MFA if prompted, and grant consent on HH. Run `python -m agent.applications check-hh` in a new process on the same host to verify the saved applicant session. The CLI uses the system credential store for OAuth credentials, with no plaintext fallback.
4. Run `python -m agent.applications preview private/reviewed.json --hh` on a verified HH vacancy to list eligible resumes. Add `--html` for the offline browser preview. A unique matching title is preselected. Ambiguous or missing matches require a local choice. If HH indicates a test or external application form, the preview gives a manual handoff and retains draft answers. The application commands never send requests to application submission endpoints.

Keep actual account information, draft answers, CVs and browser profiles outside tracked files. Use the same durable host vault for subsequent runs, including after a browser restart. On an ephemeral host without persistent credential storage, reconnecting may be required.

## Tests

```sh
python -m unittest discover -s tests -v
```

Tests use synthetic vacancies, credentials, and HH responses.
