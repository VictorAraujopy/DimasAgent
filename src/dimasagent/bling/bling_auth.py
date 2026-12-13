"""Get, renew and keep the tokens that open the Bling API to Dimas's own Bling app.

Bling uses OAuth 2.0 with an authorization code: a person authorizes the app
once (scripts/bling_authorize.py), and from then on the refresh token buys a
new access token before the old one expires. Every renewal also brings a new
refresh token and Bling refuses the old one, so the token file is rewritten
each time. The app is Dimas's alone, so no other agent renews these tokens.
"""

import json
import os
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode

import httpx
from pydantic import BaseModel, SecretStr

from dimasagent.settings import BlingSettings

# Same relative path on the Mac and in the container, which mounts data/bling/ at the same place.
BLING_TOKEN_FILE = Path("data/bling/bling_tokens.json")
BLING_AUTHORIZE_URL = "https://www.bling.com.br/Api/v3/oauth/authorize"
BLING_TOKEN_URL = "https://api.bling.com.br/Api/v3/oauth/token"
# Opaque tokens are deprecated: this header makes Bling issue JWTs instead.
TOKEN_REQUEST_HEADERS = {"enable-jwt": "1"}
REQUEST_TIMEOUT_SECONDS = 30
# Renew this early: if the token endpoint fails, the next requests try again while the old access token still works.
REFRESH_MARGIN = timedelta(minutes=30)
# Error type Bling sends for a refresh token it no longer accepts (expired, revoked or already used).
INVALID_GRANT_ERROR = "invalid_grant"
ERROR_BODY_PREVIEW_LENGTH = 300


class BlingTokens(BaseModel):
    """The pair of tokens Bling hands out, plus when the access token stops working."""

    access_token: SecretStr
    refresh_token: SecretStr
    access_token_expires_at: datetime


class BlingTokenRequestError(RuntimeError):
    """The token endpoint did not hand out tokens; trying again later may work."""


class BlingAuthorizationLostError(BlingTokenRequestError):
    """There is no valid refresh token: someone has to run scripts/bling_authorize.py again."""


def build_authorization_url(settings: BlingSettings, state: str) -> str:
    """Return the Bling consent page link; Bling sends the browser back with the same state."""
    query = urlencode({"response_type": "code", "client_id": settings.client_id, "state": state})
    return f"{BLING_AUTHORIZE_URL}?{query}"


def exchange_authorization_code(settings: BlingSettings, authorization_code: str) -> BlingTokens:
    """Trade the one-time code from the authorization redirect for the first tokens."""
    response = post_to_token_endpoint(settings, {"grant_type": "authorization_code", "code": authorization_code})
    if not response.is_success:
        raise BlingTokenRequestError(describe_failure(response))
    return tokens_from_response(response)


def ensure_fresh_tokens(settings: BlingSettings, token_file: Path = BLING_TOKEN_FILE) -> BlingTokens:
    """Return usable tokens, renewing and saving them first when the access token is about to expire."""
    saved_tokens = load_tokens(token_file)
    time_left = saved_tokens.access_token_expires_at - datetime.now(UTC)
    if time_left > REFRESH_MARGIN:
        return saved_tokens
    renewed_tokens = refresh_tokens(settings, saved_tokens)
    # Save before anything else: Bling already refuses the old refresh token.
    save_tokens(renewed_tokens, token_file)
    return renewed_tokens


def refresh_tokens(settings: BlingSettings, current_tokens: BlingTokens) -> BlingTokens:
    """Trade the current refresh token for a new access token and a new refresh token."""
    form = {"grant_type": "refresh_token", "refresh_token": current_tokens.refresh_token.get_secret_value()}
    response = post_to_token_endpoint(settings, form)
    if is_rejected_refresh_token(response):
        raise BlingAuthorizationLostError(describe_failure(response))
    if not response.is_success:
        raise BlingTokenRequestError(describe_failure(response))
    return tokens_from_response(response)


def is_rejected_refresh_token(response: httpx.Response) -> bool:
    """Tell whether Bling refused the refresh token itself, not the app or the request."""
    if response.is_success:
        return False
    try:
        error_type = response.json()["error"]["type"]
    except (ValueError, KeyError, TypeError):
        return False
    return error_type == INVALID_GRANT_ERROR


def post_to_token_endpoint(settings: BlingSettings, form: dict[str, str]) -> httpx.Response:
    """POST one grant to the token endpoint, authenticated as the app (client id and secret)."""
    app_credentials = (settings.client_id, settings.client_secret.get_secret_value())
    try:
        return httpx.post(
            BLING_TOKEN_URL,
            data=form,
            auth=app_credentials,
            headers=TOKEN_REQUEST_HEADERS,
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
    except httpx.HTTPError as network_error:
        raise BlingTokenRequestError(f"Bling token endpoint unreachable: {network_error}") from network_error


def tokens_from_response(response: httpx.Response) -> BlingTokens:
    """Read Bling's token answer, turning its lifetime in seconds into an expiry time."""
    answer = response.json()
    received_at = datetime.now(UTC)
    return BlingTokens(
        access_token=answer["access_token"],
        refresh_token=answer["refresh_token"],
        access_token_expires_at=received_at + timedelta(seconds=answer["expires_in"]),
    )


def describe_failure(response: httpx.Response) -> str:
    """Say what the token endpoint answered, for the error message."""
    return f"Bling token endpoint answered {response.status_code}: {response.text[:ERROR_BODY_PREVIEW_LENGTH]}"


def load_tokens(token_file: Path) -> BlingTokens:
    """Read the tokens saved by the last authorization or renewal."""
    if not token_file.exists():
        raise BlingAuthorizationLostError(f"no Bling tokens at {token_file}: run scripts/bling_authorize.py")
    return BlingTokens.model_validate_json(token_file.read_text())


def save_tokens(tokens: BlingTokens, token_file: Path) -> None:
    """Write the tokens so the file always holds either the old pair or the new one, never half."""
    file_content = json.dumps({
        "access_token": tokens.access_token.get_secret_value(),
        "refresh_token": tokens.refresh_token.get_secret_value(),
        "access_token_expires_at": tokens.access_token_expires_at.isoformat(),
    })
    token_file.parent.mkdir(parents=True, exist_ok=True)
    # mkstemp creates the file readable by this user only. Same folder, so the rename below is atomic.
    temporary_descriptor, temporary_name = tempfile.mkstemp(dir=token_file.parent, prefix=".bling_tokens.")
    try:
        with os.fdopen(temporary_descriptor, "w") as temporary_file:
            temporary_file.write(file_content)
            temporary_file.flush()
            os.fsync(temporary_file.fileno())
        os.replace(temporary_name, token_file)
    finally:
        # After a successful replace the temporary name no longer exists.
        Path(temporary_name).unlink(missing_ok=True)
