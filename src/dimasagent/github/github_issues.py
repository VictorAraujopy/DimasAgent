"""Open issues in the GitHub repository that gets the tickets.

The repository may be public, so whoever calls this keeps names and personal
data out of the title and the body.
"""

import httpx

from dimasagent.github.issue_schema import CreatedIssue
from dimasagent.settings import GitHubSettings

GITHUB_API_URL = "https://api.github.com"
GITHUB_HEADERS = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
REQUEST_TIMEOUT_SECONDS = 30
ERROR_BODY_PREVIEW_LENGTH = 300


class GitHubRequestError(RuntimeError):
    """GitHub did not do what was asked; trying again later may work."""


def open_issue(settings: GitHubSettings, title: str, body: str) -> CreatedIssue:
    """Open an issue in the tickets repository and return its number and link."""
    response = post(settings, f"/repos/{settings.issues_repository}/issues", {"title": title, "body": body})
    created_issue = response.json()
    return CreatedIssue(number=created_issue["number"], url=created_issue["html_url"])


def post(settings: GitHubSettings, path: str, json_body: dict) -> httpx.Response:
    """Send one authenticated POST to the GitHub API and return its successful response."""
    headers = {**GITHUB_HEADERS, "Authorization": f"Bearer {settings.token.get_secret_value()}"}
    try:
        response = httpx.post(f"{GITHUB_API_URL}{path}", headers=headers, json=json_body, timeout=REQUEST_TIMEOUT_SECONDS)
    except httpx.HTTPError as network_error:
        raise GitHubRequestError(f"GitHub unreachable on POST {path}: {network_error}") from network_error
    if not response.is_success:
        raise GitHubRequestError(f"GitHub answered {response.status_code} to POST {path}: {response.text[:ERROR_BODY_PREVIEW_LENGTH]}")
    return response
