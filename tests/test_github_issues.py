"""Tests for opening issues on GitHub, with the API replaced by a fake."""

import httpx
import pytest

from dimasagent.github import github_issues
from dimasagent.github.github_issues import GitHubRequestError, open_issue
from fake_settings import github_settings


class FakeGitHub:
    """Stands in for httpx.post: keeps every request and answers with the given status."""

    def __init__(self, issue_status: int = 201) -> None:
        self.issue_status = issue_status
        self.requests: list[tuple[str, dict, dict]] = []

    def post(self, url: str, headers: dict, json: dict, timeout: float) -> httpx.Response:
        """Record the request and answer like GitHub."""
        self.requests.append((url, headers, json))
        return httpx.Response(self.issue_status, json={"number": 7, "html_url": "https://github.com/someone/tickets/issues/7"})


def use_fake_github(monkeypatch: pytest.MonkeyPatch, fake_github: FakeGitHub) -> FakeGitHub:
    """Send this test's requests to the fake GitHub."""
    monkeypatch.setattr(github_issues.httpx, "post", fake_github.post)
    return fake_github


def test_an_issue_is_posted_with_the_title_body_and_token(monkeypatch: pytest.MonkeyPatch) -> None:
    """One POST to the repository's issues, authenticated with the token; the answer gives the number and link."""
    fake_github = use_fake_github(monkeypatch, FakeGitHub())

    issue = open_issue(github_settings(), "Preço errado", "O preço do produto X veio errado.")

    assert issue.number == 7
    assert issue.url == "https://github.com/someone/tickets/issues/7"
    sent_url, sent_headers, sent_body = fake_github.requests[0]
    assert sent_url == "https://api.github.com/repos/someone/tickets/issues"
    assert sent_headers["Authorization"] == "Bearer test-github-token"
    assert sent_body == {"title": "Preço errado", "body": "O preço do produto X veio errado."}


def test_a_refused_issue_becomes_a_github_request_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """A token without permission (403) is reported with GitHub's status."""
    use_fake_github(monkeypatch, FakeGitHub(issue_status=403))

    with pytest.raises(GitHubRequestError, match="403"):
        open_issue(github_settings(), "Preço errado", "O preço do produto X veio errado.")
