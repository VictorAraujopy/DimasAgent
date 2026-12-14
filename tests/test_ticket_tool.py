"""Tests for the ticket tool, with GitHub replaced by a fake."""

import logging
from datetime import timedelta

import pytest

from dimasagent.github.github_issues import GitHubRequestError
from dimasagent.github.issue_schema import CreatedIssue
from dimasagent.bot.rate_limiter import RateLimiter
from dimasagent.tools import ticket_tool
from dimasagent.tools.ticket_tool import OpenTicketArguments, OpenTicketTool
from dimasagent.tools.tool_schema import Requester, ToolError
from fake_settings import github_settings

REQUESTER = Requester(user_id=111, name="Ana", chat_id=111, message_text="")
ARGUMENTS = OpenTicketArguments(title="Preço errado", description="O preço do produto X veio errado.")


def ticket_tool_allowing(tickets_per_day: int) -> OpenTicketTool:
    """A ticket tool with the given daily limit per person."""
    return OpenTicketTool(github_settings(), RateLimiter(tickets_per_day, timedelta(days=1)))


def test_the_ticket_carries_no_name_and_who_asked_goes_to_the_local_log(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The issue may be public: its body has no name, the log keeps who asked, and the LLM gets the ticket number."""
    caplog.set_level(logging.INFO, logger=ticket_tool.__name__)
    sent_bodies: list[str] = []

    def fake_open_issue(settings: object, title: str, body: str) -> CreatedIssue:
        sent_bodies.append(body)
        return CreatedIssue(number=7, url="https://github.com/someone/tickets/issues/7")

    monkeypatch.setattr(ticket_tool, "open_issue", fake_open_issue)

    result = ticket_tool_allowing(5).run(ARGUMENTS, REQUESTER)

    assert result["ticket_number"] == 7
    assert sent_bodies[0].startswith("O preço do produto X veio errado.")
    assert sent_bodies[0].endswith("Aberto pelo Dimas (Telegram).")
    assert "Ana" not in sent_bodies[0]
    assert "ticket #7 opened for user 111 (Ana)" in caplog.text


def test_a_person_over_the_daily_limit_gets_no_ticket(monkeypatch: pytest.MonkeyPatch) -> None:
    """The second ticket of the day is refused when the limit is one."""
    monkeypatch.setattr(ticket_tool, "open_issue", lambda settings, title, body: CreatedIssue(number=1, url="u"))
    tool = ticket_tool_allowing(1)
    tool.run(ARGUMENTS, REQUESTER)

    with pytest.raises(ToolError, match="limit"):
        tool.run(ARGUMENTS, REQUESTER)


def test_a_github_failure_tells_the_person_to_try_again_later(monkeypatch: pytest.MonkeyPatch) -> None:
    """GitHub down or refusing becomes a message the LLM can pass on."""

    def fail(settings: object, title: str, body: str) -> None:
        raise GitHubRequestError("GitHub answered 503")

    monkeypatch.setattr(ticket_tool, "open_issue", fail)

    with pytest.raises(ToolError, match="try again later"):
        ticket_tool_allowing(5).run(ARGUMENTS, REQUESTER)
