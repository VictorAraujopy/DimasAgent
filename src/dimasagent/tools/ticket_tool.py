"""Tool that opens a ticket for the developer: an issue in the project's GitHub repository.

The repository may be public, so the issue carries no names: who asked for
each ticket goes only to the local log.
"""

import logging

from pydantic import BaseModel, Field

from dimasagent.github.github_issues import GitHubRequestError, open_issue
from dimasagent.bot.rate_limiter import RateLimiter
from dimasagent.settings import GitHubSettings
from dimasagent.tools.tool_schema import Requester, Tool, ToolError

LOGGER = logging.getLogger(__name__)
ISSUE_FOOTER = "\n\n---\nAberto pelo Dimas (Telegram)."


class OpenTicketArguments(BaseModel):
    """What the LLM sends to open_ticket."""

    title: str = Field(min_length=5, max_length=120, description="Short summary of the problem or request, in Portuguese.")
    description: str = Field(
        min_length=10,
        max_length=4000,
        description="What happened or what is wanted, with the details from the conversation "
        "(product, what was expected, what came out), in Portuguese. "
        "Never a name or personal data of anyone: anyone can read the ticket.",
    )


class OpenTicketTool(Tool):
    """Open a ticket for the developer of this assistant."""

    name = "open_ticket"
    description = (
        "Open a ticket for the developer of this assistant: a bug, wrong data, or a request for something new. "
        "Only call it after showing the title and description to the person and getting a clear yes."
    )
    arguments_shape = OpenTicketArguments

    def __init__(self, github_settings: GitHubSettings, ticket_limiter: RateLimiter) -> None:
        """Open issues with these settings, at most as often as the limiter allows each person."""
        self.github_settings = github_settings
        self.ticket_limiter = ticket_limiter

    def run(self, arguments: OpenTicketArguments, requester: Requester) -> dict:
        """Open the ticket as a GitHub issue, keep who asked for it in the local log only, and return its number."""
        if not self.ticket_limiter.allow(requester.user_id):
            raise ToolError("this person reached today's ticket limit: ask them to wait until tomorrow")
        issue_body = f"{arguments.description}{ISSUE_FOOTER}"
        try:
            issue = open_issue(self.github_settings, arguments.title, issue_body)
        except GitHubRequestError as github_error:
            LOGGER.warning("GitHub failed: %s", github_error)
            raise ToolError("GitHub did not answer: tell the person to try again later") from github_error
        LOGGER.info("ticket #%d opened for user %d (%s)", issue.number, requester.user_id, requester.name)
        return {"ticket_number": issue.number, "url": issue.url}
