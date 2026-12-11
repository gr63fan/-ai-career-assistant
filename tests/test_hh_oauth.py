import base64
import hashlib
import io
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

from agent.hh import HHError, receive_code


class MemoryRequest:
    def __init__(self, query):
        self.request = io.BytesIO(
            f"GET /oauth/callback?{query} HTTP/1.1\r\nHost: 127.0.0.1:8765\r\n\r\n".encode()
        )
        self.response = bytearray()

    def settimeout(self, _timeout):
        pass

    def makefile(self, _mode, _buffering):
        return self.request

    def sendall(self, data):
        self.response.extend(data)


class OAuthCallbackTests(unittest.TestCase):
    def run_callback(self, responses):
        requests = []
        auth_params = {}

        def bind_callback(_address, handler):
            nonlocal request_handler
            request_handler = handler
            return server

        def simulate_browser(url):
            auth_params.update(parse_qs(urlsplit(url).query))
            return True

        responses = iter(responses)
        request_handler = None
        with patch("agent.hh.HTTPServer", side_effect=bind_callback) as factory:
            server = factory.return_value
            server.__enter__.return_value = server

            def handle_request():
                params = next(responses)
                query = {key: auth_params["state"][0] if value is None else value
                         for key, value in params.items()}
                connection = MemoryRequest(urlencode(query))
                request_handler(connection, ("127.0.0.1", 0), server)
                requests.append(int(connection.response.split(b" ", 2)[1]))
                self.assertIn(b"Cache-Control: no-store", connection.response)

            server.handle_request.side_effect = handle_request
            result = receive_code("fixture_client", simulate_browser)
        return result, requests, auth_params

    def test_rejects_bad_state_accepts_valid_callback_and_binds_pkce(self):
        (code, verifier), statuses, params = self.run_callback([
            {"state": "incorrect", "code": "invalid-code"},
            {"state": None, "code": "fixture-code"},
        ])
        self.assertEqual(statuses, [400, 200])
        self.assertEqual(code, "fixture-code")
        self.assertEqual(params["code_challenge_method"], ["S256"])
        expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        self.assertEqual(params["code_challenge"], [expected])

    def test_denial_fails_with_no_authorization_code(self):
        with self.assertRaisesRegex(HHError, "declined"):
            self.run_callback([{"state": None, "error": "access_denied"}])
