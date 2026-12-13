"""Authorize Dimas's Bling app once and save the first tokens.

Opens the Bling consent page in the browser, then waits on 127.0.0.1 (reachable
only from this machine) for Bling to send the browser back with a one-time
code. The code expires in 30 seconds, so it is traded for tokens right away.
Run it at installation, or when the log says the Bling authorization was lost.
Usage, from the project root: uv run python scripts/bling_authorize.py
"""

import secrets
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

from dimasagent.bling.bling_auth import BLING_TOKEN_FILE, build_authorization_url, exchange_authorization_code, save_tokens
from dimasagent.settings import BlingSettings, load_settings

# Must match the redirect link registered in the Bling app: http://localhost:8765/callback
CALLBACK_HOST = "127.0.0.1"
CALLBACK_PORT = 8765
CALLBACK_PATH = "/callback"
WAIT_FOR_CALLBACK_SECONDS = 300


class CallbackServer(HTTPServer):
    """Local server that keeps the first callback carrying the expected state."""

    def __init__(self, expected_state: str) -> None:
        """Listen on this machine only, remembering which state the callback must bring."""
        super().__init__((CALLBACK_HOST, CALLBACK_PORT), CallbackHandler)
        self.expected_state = expected_state
        self.callback_query: dict[str, str] | None = None


class CallbackHandler(BaseHTTPRequestHandler):
    """Answers Bling's redirect; any other request gets 404."""

    server: CallbackServer
    # Browsers may open a connection ahead of time and send nothing on it: don't wait on it forever.
    timeout = 10

    def do_GET(self) -> None:
        """Keep the query of a callback with the expected state and tell the browser it can close."""
        requested_url = urlparse(self.path)
        query = {name: values[0] for name, values in parse_qs(requested_url.query).items()}
        if requested_url.path != CALLBACK_PATH or query.get("state") != self.server.expected_state:
            # Only the path: the query may carry a one-time code.
            print(f"Ignored a request to {requested_url.path}", flush=True)
            self.send_text(404, "Not found.")
            return
        self.server.callback_query = query
        self.send_text(200, "Bling answered. You can close this tab and go back to the terminal.")

    def send_text(self, status: int, text: str) -> None:
        """Send a plain text page to the browser."""
        body = text.encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        """Stay quiet: the default request log would print the one-time code to the terminal."""


def wait_for_callback(authorization_url: str, expected_state: str) -> dict[str, str]:
    """Open the consent page and answer requests until Bling sends the browser back."""
    with CallbackServer(expected_state) as callback_server:
        webbrowser.open(authorization_url)
        print(f"Authorize the app in the browser. If it did not open, open this link:\n{authorization_url}", flush=True)
        deadline = time.monotonic() + WAIT_FOR_CALLBACK_SECONDS
        while callback_server.callback_query is None:
            seconds_left = deadline - time.monotonic()
            if seconds_left <= 0:
                raise SystemExit(f"No answer from Bling in {WAIT_FOR_CALLBACK_SECONDS} s. Run the script again.")
            callback_server.timeout = seconds_left
            callback_server.handle_request()
        return callback_server.callback_query


def authorization_code_from(callback_query: dict[str, str]) -> str:
    """Return the one-time code, or stop when Bling did not authorize the app."""
    if "error" in callback_query:
        raise SystemExit(f"Bling did not authorize the app: {callback_query['error']}")
    if "code" not in callback_query:
        raise SystemExit("Bling sent the browser back without a code.")
    return callback_query["code"]


def main() -> None:
    """Authorize the app, trade the code for tokens and save them."""
    settings = load_settings(BlingSettings)
    expected_state = secrets.token_urlsafe(32)
    callback_query = wait_for_callback(build_authorization_url(settings, expected_state), expected_state)
    authorization_code = authorization_code_from(callback_query)
    tokens = exchange_authorization_code(settings, authorization_code)
    save_tokens(tokens, BLING_TOKEN_FILE)
    print(f"Tokens saved to {BLING_TOKEN_FILE}. The access token expires at {tokens.access_token_expires_at}.")


if __name__ == "__main__":
    main()
