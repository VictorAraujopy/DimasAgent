"""Tests for taking the files BudgetAgent drops in the inbox folder into the quote store."""

import json
import logging
import stat
from pathlib import Path

import pytest

from dimasagent.quotes import quote_inbox
from dimasagent.quotes.quote_inbox import create_inbox_folder, receive_waiting_quotes
from dimasagent.quotes.quote_store import QuoteStore
from fake_quotes import CHAT_REQUEST_ID, CUSTOMER_EMAIL, OTHER_CHAT_ID, RECIPIENT_CHAT_ID, invented_chat_handoff, invented_handoff


def inbox_and_store(tmp_path: Path) -> tuple[Path, QuoteStore]:
    """An empty inbox folder and an empty store, in the test's own folder."""
    inbox_folder = tmp_path / "quote_inbox"
    create_inbox_folder(inbox_folder)
    return inbox_folder, QuoteStore(tmp_path / "quotes.db")


def test_a_whole_file_is_stored_for_the_chat_and_then_deleted(tmp_path: Path) -> None:
    """The quote is kept before the file goes, so nothing is lost if Dimas stops in between."""
    inbox_folder, store = inbox_and_store(tmp_path)
    (inbox_folder / "quote-1.json").write_text(invented_handoff().model_dump_json())

    receive_waiting_quotes(store, inbox_folder, RECIPIENT_CHAT_ID)

    assert [(stored.number, stored.chat_id) for stored in store.quotes_to_send()] == [(1, RECIPIENT_CHAT_ID)]
    assert list(inbox_folder.iterdir()) == []


def test_a_file_still_being_written_is_left_alone(tmp_path: Path) -> None:
    """BudgetAgent writes under a temporary name and renames at the end: only .json files are whole."""
    inbox_folder, store = inbox_and_store(tmp_path)
    (inbox_folder / "quote-1.json.tmp").write_text('{"schema_version": 1, "kind": "quo')

    receive_waiting_quotes(store, inbox_folder, RECIPIENT_CHAT_ID)

    assert store.quotes_to_send() == []
    assert (inbox_folder / "quote-1.json.tmp").exists()


def test_the_same_email_handed_over_again_is_only_deleted(tmp_path: Path) -> None:
    """A second file for an e-mail already stored makes no second quote."""
    inbox_folder, store = inbox_and_store(tmp_path)
    for _ in range(2):
        (inbox_folder / "quote-1.json").write_text(invented_handoff().model_dump_json())
        receive_waiting_quotes(store, inbox_folder, RECIPIENT_CHAT_ID)

    assert len(store.quotes_to_send()) == 1
    assert list(inbox_folder.iterdir()) == []


def test_a_file_outside_the_contract_is_deleted_and_logged_without_its_values(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A changed contract on one side only must not become a half-read quote, nor put customer data in the log."""
    caplog.set_level(logging.WARNING, logger=quote_inbox.__name__)
    inbox_folder, store = inbox_and_store(tmp_path)
    handoff_json = invented_handoff().model_dump(mode="json")
    handoff_json["quote"]["number"] = "AG-9"
    (inbox_folder / "quote-1.json").write_text(json.dumps(handoff_json))

    receive_waiting_quotes(store, inbox_folder, RECIPIENT_CHAT_ID)

    assert store.quotes_to_send() == []
    assert list(inbox_folder.iterdir()) == []
    assert "quote.number: extra_forbidden" in caplog.text
    assert CUSTOMER_EMAIL not in caplog.text


def test_a_file_that_is_not_json_is_deleted_too(tmp_path: Path) -> None:
    """Broken JSON is one more way of not matching the contract."""
    inbox_folder, store = inbox_and_store(tmp_path)
    (inbox_folder / "quote-1.json").write_text("isto não é JSON")

    receive_waiting_quotes(store, inbox_folder, RECIPIENT_CHAT_ID)

    assert store.quotes_to_send() == []
    assert list(inbox_folder.iterdir()) == []


def test_the_inbox_folder_is_open_to_its_owner_only(tmp_path: Path) -> None:
    """The files in it carry customer data."""
    inbox_folder, _ = inbox_and_store(tmp_path)

    assert stat.S_IMODE(inbox_folder.stat().st_mode) == 0o700


def test_a_chat_quote_is_stored_for_the_chat_that_asked(tmp_path: Path) -> None:
    """The recipient's chat is for e-mails: the quote of a chat request goes back to the chat that made it."""
    inbox_folder, store = inbox_and_store(tmp_path)
    store.add_chat_request(CHAT_REQUEST_ID, OTHER_CHAT_ID)
    (inbox_folder / "quote-1.json").write_text(invented_chat_handoff().model_dump_json())

    receive_waiting_quotes(store, inbox_folder, RECIPIENT_CHAT_ID)

    assert [(stored.number, stored.chat_id) for stored in store.quotes_to_send()] == [(1, OTHER_CHAT_ID)]
    assert list(inbox_folder.iterdir()) == []


def test_a_quote_for_a_chat_request_never_made_here_is_deleted_and_logged(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """Nobody asked for it here, so it has no chat to go to."""
    caplog.set_level(logging.WARNING, logger=quote_inbox.__name__)
    inbox_folder, store = inbox_and_store(tmp_path)
    (inbox_folder / "quote-1.json").write_text(invented_chat_handoff().model_dump_json())

    receive_waiting_quotes(store, inbox_folder, RECIPIENT_CHAT_ID)

    assert store.quotes_to_send() == []
    assert list(inbox_folder.iterdir()) == []
    assert "answers a chat request never made here" in caplog.text
