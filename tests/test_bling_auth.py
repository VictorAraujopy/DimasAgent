"""Tests for the tokens of the bot's own Bling app, with the token endpoint replaced by fakes."""

import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from dimasagent.bling import bling_auth
from dimasagent.bling.bling_auth import (
    BlingAuthorizationLostError,
    BlingTokenRequestError,
    BlingTokens,
    build_authorization_url,
    ensure_fresh_tokens,
    exchange_authorization_code,
    load_tokens,
    save_tokens,
)
from fake_settings import bling_settings

SIX_HOURS_IN_SECONDS = 21600


def tokens(name: str, minutes_left: float) -> BlingTokens:
    """Invented tokens named after a pair ("old", "new"...) that expire in the given minutes."""
    return BlingTokens(
        access_token=f"{name}-access",
        refresh_token=f"{name}-refresh",
        access_token_expires_at=datetime.now(UTC) + timedelta(minutes=minutes_left),
    )


def token_answer(name: str) -> httpx.Response:
    """Bling's answer to a granted request, handing out the named pair for 6 hours."""
    answer = {"access_token": f"{name}-access", "refresh_token": f"{name}-refresh", "expires_in": SIX_HOURS_IN_SECONDS}
    return httpx.Response(200, json=answer)


def invalid_grant_answer() -> httpx.Response:
    """Bling's answer to a refresh token it no longer accepts."""
    return httpx.Response(400, json={"error": {"type": "invalid_grant", "message": "invalid_grant"}})


def refuse_requests(*args: object, **kwargs: object) -> None:
    """Fail the test: no request was expected."""
    raise AssertionError("no request to Bling was expected")


@pytest.fixture
def token_file(tmp_path: Path) -> Path:
    """A token file inside the test's own folder, never the real one."""
    return tmp_path / "bling_tokens.json"


def test_the_authorization_link_asks_for_a_code_for_this_app_with_the_given_state() -> None:
    """The consent page link carries the app's client id and the state to check on the way back."""
    authorization_url = urlparse(build_authorization_url(bling_settings(), "random-state"))

    query = parse_qs(authorization_url.query)
    assert authorization_url.netloc == "www.bling.com.br"
    assert query == {"response_type": ["code"], "client_id": ["test-client-id"], "state": ["random-state"]}


def test_the_code_is_traded_as_the_app_for_jwt_tokens(monkeypatch: pytest.MonkeyPatch) -> None:
    """The one-time code goes with the app's id and secret, asking for JWTs; the lifetime becomes an expiry time."""
    sent_requests: list[dict] = []

    def fake_post(url: str, **request: object) -> httpx.Response:
        sent_requests.append(request)
        return token_answer("first")

    monkeypatch.setattr(bling_auth.httpx, "post", fake_post)

    first_tokens = exchange_authorization_code(bling_settings(), "one-time-code")

    assert sent_requests[0]["data"] == {"grant_type": "authorization_code", "code": "one-time-code"}
    assert sent_requests[0]["auth"] == ("test-client-id", "test-client-secret")
    assert sent_requests[0]["headers"]["enable-jwt"] == "1"
    assert first_tokens.refresh_token.get_secret_value() == "first-refresh"
    expected_expiry = datetime.now(UTC) + timedelta(seconds=SIX_HOURS_IN_SECONDS)
    assert abs(first_tokens.access_token_expires_at - expected_expiry) < timedelta(seconds=5)


def test_tokens_far_from_expiry_are_used_without_asking_bling(token_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """With an hour left (more than the margin), the saved pair is returned as it is."""
    save_tokens(tokens("saved", minutes_left=60), token_file)
    monkeypatch.setattr(bling_auth.httpx, "post", refuse_requests)

    fresh_tokens = ensure_fresh_tokens(bling_settings(), token_file)

    assert fresh_tokens.refresh_token.get_secret_value() == "saved-refresh"


def test_tokens_about_to_expire_are_renewed_and_saved(token_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Inside the margin, the refresh token buys a new pair, which goes to the file before being used."""
    save_tokens(tokens("old", minutes_left=10), token_file)
    sent_forms: list[dict] = []

    def fake_post(url: str, data: dict, **request: object) -> httpx.Response:
        sent_forms.append(data)
        return token_answer("new")

    monkeypatch.setattr(bling_auth.httpx, "post", fake_post)

    fresh_tokens = ensure_fresh_tokens(bling_settings(), token_file)

    assert sent_forms == [{"grant_type": "refresh_token", "refresh_token": "old-refresh"}]
    assert fresh_tokens.access_token.get_secret_value() == "new-access"
    assert load_tokens(token_file).refresh_token.get_secret_value() == "new-refresh"


def test_a_refused_refresh_token_means_the_authorization_is_lost(token_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Bling refuses the refresh token itself: only authorizing the app again brings the access back."""
    save_tokens(tokens("old", minutes_left=10), token_file)
    monkeypatch.setattr(bling_auth.httpx, "post", lambda url, **request: invalid_grant_answer())

    with pytest.raises(BlingAuthorizationLostError):
        ensure_fresh_tokens(bling_settings(), token_file)


def test_any_other_token_failure_is_worth_trying_again(token_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Bling down is not a lost authorization: the old pair stays in the file for the next try."""
    save_tokens(tokens("old", minutes_left=10), token_file)
    monkeypatch.setattr(bling_auth.httpx, "post", lambda url, **request: httpx.Response(503, text="unavailable"))

    with pytest.raises(BlingTokenRequestError) as raised:
        ensure_fresh_tokens(bling_settings(), token_file)

    assert not isinstance(raised.value, BlingAuthorizationLostError)
    assert load_tokens(token_file).refresh_token.get_secret_value() == "old-refresh"


def test_a_missing_token_file_means_the_app_was_never_authorized(token_file: Path) -> None:
    """No file: the message points to the authorization script."""
    with pytest.raises(BlingAuthorizationLostError, match="bling_authorize.py"):
        ensure_fresh_tokens(bling_settings(), token_file)


def test_saved_tokens_read_back_the_same_and_only_the_owner_can_read_them(token_file: Path) -> None:
    """The file holds the same pair, is readable by its owner only, and the temporary file is gone."""
    original_tokens = tokens("saved", minutes_left=360)

    save_tokens(original_tokens, token_file)

    assert load_tokens(token_file) == original_tokens
    assert stat.S_IMODE(token_file.stat().st_mode) == 0o600
    assert [path.name for path in token_file.parent.iterdir()] == ["bling_tokens.json"]
