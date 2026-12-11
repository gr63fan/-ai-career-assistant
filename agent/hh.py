"""HeadHunter applicant OAuth and read-only vacancy inspection."""

import base64
import hashlib
import json
import re
import secrets
import sys
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

API = "https://api.hh.ru"
REDIRECT_URI = "http://127.0.0.1:8765/oauth/callback"


class HHError(RuntimeError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class CredentialStore:
    """Use only the system credential store, with no plaintext fallback."""

    def __init__(self):
        try:
            if sys.platform == "win32":
                from keyring.backends.Windows import WinVaultKeyring as Vault
            elif sys.platform == "darwin":
                from keyring.backends.macOS import Keyring as Vault
            else:
                from keyring.backends.SecretService import Keyring as Vault
            self.vault = Vault()
            if self.vault.priority <= 0:
                raise RuntimeError
        except Exception:
            raise HHError("System credential store unavailable. Install keyring and unlock the vault.") from None

    def load(self, client_id):
        try:
            value = self.vault.get_password("ai-career-assistant.hh", client_id)
            return json.loads(value) if value else None
        except Exception:
            raise HHError("Could not read the HH session from the system credential store.") from None

    def save(self, client_id, session):
        try:
            self.vault.set_password("ai-career-assistant.hh", client_id, json.dumps(session))
        except Exception:
            raise HHError("Could not save the HH session to the system credential store.") from None


def receive_code(client_id, open_browser=webbrowser.open):
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    query = urlencode({
        "response_type": "code", "client_id": client_id, "state": state,
        "redirect_uri": REDIRECT_URI, "code_challenge": challenge, "code_challenge_method": "S256",
    })
    result = []

    class Callback(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(3)

        def log_message(self, *_):
            pass

        def do_GET(self):
            url = urlsplit(self.path)
            params = parse_qs(url.query)
            actual_state = params.get("state", [])
            codes = params.get("code", [])
            valid = (
                self.headers.get("Host") == "127.0.0.1:8765"
                and url.path == "/oauth/callback"
                and len(actual_state) == 1
                and secrets.compare_digest(actual_state[0].encode(), state.encode())
            )
            accepted = valid and len(codes) == 1 and not params.get("error")
            if valid:
                result.append(codes[0] if accepted else None)
            self.send_response(200 if accepted else 400)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(b"Return to the assistant." if accepted else b"Authorization callback rejected.")

    try:
        with HTTPServer(("127.0.0.1", 8765), Callback) as server:
            server.timeout = 1
            if not open_browser("https://hh.ru/oauth/authorize?" + query):
                raise HHError("Could not open the browser on this machine.")
            deadline = time.monotonic() + 300
            while not result and time.monotonic() < deadline:
                server.handle_request()
    except OSError:
        raise HHError("Could not start the callback at 127.0.0.1:8765.") from None
    if not result or not result[0]:
        raise HHError("HH authorization was declined or timed out.")
    return result[0], verifier


class HeadHunter:
    def __init__(self, client_id, user_agent, store, *, opener=None, clock=time.time):
        if not client_id or not user_agent or "\r" in user_agent or "\n" in user_agent:
            raise HHError("Set HH_CLIENT_ID and HH_USER_AGENT for the registered application.")
        self.client_id = client_id
        self.user_agent = user_agent
        self.store = store
        self.opener = opener or build_opener(NoRedirect())
        self.clock = clock

    def _read_json(self, request):
        try:
            with self.opener.open(request, timeout=15) as response:
                payload = json.load(response)
        except HTTPError as exc:
            status = exc.code
            exc.close()
            raise HHError(f"HH returned HTTP {status}. Check the application's access and account consent.") from None
        except (URLError, OSError, ValueError):
            raise HHError("Could not read the HH API response.") from None
        if not isinstance(payload, dict):
            raise HHError("Unexpected HH API response.")
        return payload

    def _exchange(self, fields):
        headers = {"User-Agent": self.user_agent, "Content-Type": "application/x-www-form-urlencoded"}
        payload = self._read_json(Request(API + "/token", urlencode(fields).encode(), headers, method="POST"))
        access = payload.get("access_token")
        refresh = payload.get("refresh_token")
        lifetime = payload.get("expires_in")
        if not all(isinstance(value, str) and value for value in (access, refresh)):
            raise HHError("HH did not return user credentials.")
        if type(lifetime) is not int or lifetime <= 0:
            raise HHError("HH returned an invalid token lifetime.")
        return {"access_token": access, "refresh_token": refresh, "expires_at": self.clock() + lifetime}

    def _get(self, path, access_token):
        headers = {"User-Agent": self.user_agent, "Authorization": "Bearer " + access_token}
        return self._read_json(Request(API + path, headers=headers, method="GET"))

    def authorize(self, client_secret):
        code, verifier = receive_code(self.client_id)
        session = self._exchange({
            "grant_type": "authorization_code", "client_id": self.client_id,
            "client_secret": client_secret, "code": code,
            "redirect_uri": REDIRECT_URI, "code_verifier": verifier,
        })
        self._check_applicant(session["access_token"])
        self.store.save(self.client_id, session)

    def _access_token(self):
        session = self.store.load(self.client_id)
        if not session:
            raise HHError("No saved HH session. Run authorize-hh first.")
        if self.clock() >= session["expires_at"]:
            session = self._exchange({"grant_type": "refresh_token", "refresh_token": session["refresh_token"]})
            self.store.save(self.client_id, session)
        return session["access_token"]

    def _check_applicant(self, token):
        if self._get("/me", token).get("is_applicant") is not True:
            raise HHError("HH authorization must use an applicant account.")

    def check_session(self):
        self._check_applicant(self._access_token())

    def inspect_vacancy(self, vacancy_id):
        if not isinstance(vacancy_id, str) or not re.fullmatch(r"[0-9]+", vacancy_id):
            raise HHError("Expected a numeric HH vacancy ID.")
        token = self._access_token()
        path = "/vacancies/" + vacancy_id
        vacancy = self._get(path, token)
        if vacancy.get("archived") is not False:
            raise HHError("HH API did not confirm an active vacancy.")
        if vacancy.get("response_url"):
            return {"manual_reason": "external_employer_form"}
        if vacancy.get("has_test") is True or vacancy.get("test"):
            return {"manual_reason": "employer_questionnaire"}
        if not vacancy.get("suitable_resumes_url"):
            return {"manual_reason": "resume_eligibility_unavailable"}
        resumes = []
        page = 0
        while True:
            data = self._get(path + "/suitable_resumes?" + urlencode({"page": page, "per_page": 50}), token)
            items = data.get("items")
            pages = data.get("pages")
            if not isinstance(items, list) or type(pages) is not int or not 0 <= pages <= 100:
                raise HHError("Unexpected HH resume list.")
            resumes.extend(
                {"id": item["id"], "title": item.get("title") or "HH resume"}
                for item in items
                if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"]
                and not item.get("requires_completion")
            )
            page += 1
            if page >= pages:
                return {"resumes": resumes, "letter_required": vacancy.get("response_letter_required") is True}
