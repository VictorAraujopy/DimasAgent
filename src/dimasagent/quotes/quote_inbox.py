"""Take the quotes BudgetAgent dropped in Dimas's inbox folder into the quote store.

BudgetAgent writes one JSON file per request (an e-mail, or a request typed in
the chat) under a temporary name and renames it to .json when complete, so
only whole files are read here. Each file is checked against the contract
(handoff_schema.py), stored, and only then deleted: if Dimas stops in between,
the file is read again and the store refuses its request a second time. In
normal use every file matches: BudgetAgent writes it from the same contract.
A file that does not match it (the two copies changed apart), or a quote for a
chat request never made here (a file dropped by hand, a store restored from a
backup), is never half-read: it is deleted, and the log says why, naming the
failing fields but never their values, which are customer data.
"""

import logging
from pathlib import Path

from pydantic import ValidationError
from pydantic_core import ErrorDetails

from dimasagent.quotes.handoff_schema import QuoteHandoff
from dimasagent.quotes.quote_store import QuoteStore, UnknownChatRequestError

LOGGER = logging.getLogger(__name__)

# Same relative path on the Mac and in the container; BudgetAgent's QUOTE_INBOX_DIR points here.
QUOTE_INBOX_FOLDER = Path("data/quote_inbox")
HANDOFF_FILE_PATTERN = "*.json"


def create_inbox_folder(inbox_folder: Path) -> None:
    """Create the inbox folder when it does not exist, open to this user only: quotes carry customer data."""
    inbox_folder.mkdir(mode=0o700, parents=True, exist_ok=True)


def receive_waiting_quotes(store: QuoteStore, inbox_folder: Path, recipient_chat_id: int) -> None:
    """Store every whole quote file waiting in the folder, in name order; an e-mail's quote goes to the recipient's chat."""
    for handoff_path in sorted(inbox_folder.glob(HANDOFF_FILE_PATTERN)):
        receive_quote_file(store, handoff_path, recipient_chat_id)


def receive_quote_file(store: QuoteStore, handoff_path: Path, recipient_chat_id: int) -> None:
    """Store one quote file, then delete it; a file the store cannot take is only logged, and deleted too."""
    try:
        handoff = QuoteHandoff.model_validate_json(handoff_path.read_bytes())
        quote_number = store.add(handoff, recipient_chat_id)
    except ValidationError as validation_error:
        LOGGER.error("%s does not match the quote contract, deleted: %s", handoff_path.name, failed_fields(validation_error))
    except UnknownChatRequestError:
        LOGGER.error("%s answers a chat request never made here: no chat to send it to, deleted", handoff_path.name)
    else:
        if quote_number is None:
            LOGGER.info("%s: its request already has a quote, so the file is only deleted", handoff_path.name)
        else:
            LOGGER.info("%s stored as quote %d", handoff_path.name, quote_number)
    handoff_path.unlink()


def failed_fields(validation_error: ValidationError) -> str:
    """List where the file fails and why, one field at a time, without the values."""
    problems = [field_problem(error) for error in validation_error.errors()]
    return "; ".join(problems)


def field_problem(error: ErrorDetails) -> str:
    """Write one failure as "where: kind of error", like "quote.lines.0.unit_price: greater_than"."""
    field_path = ".".join(str(part) for part in error["loc"]) or "file"
    return f"{field_path}: {error['type']}"
