"""Take the quotes BudgetAgent dropped in Dimas's inbox folder into the quote store.

BudgetAgent writes one JSON file per e-mail under a temporary name and renames
it to .json when complete, so only whole files are read here. Each file is
checked against the contract (handoff_schema.py), stored, and only then
deleted: if Dimas stops in between, the file is read again and the store
refuses its Message-ID a second time. A file that does not match the contract
goes to rejected/, never half-read, and the log says which fields failed but
never their values, which are customer data.
"""

import logging
from pathlib import Path

from pydantic import ValidationError
from pydantic_core import ErrorDetails

from dimasagent.quotes.handoff_schema import QuoteHandoff
from dimasagent.quotes.quote_store import QuoteStore

LOGGER = logging.getLogger(__name__)

# Same relative path on the Mac and in the container; BudgetAgent's QUOTE_INBOX_DIR points here.
QUOTE_INBOX_FOLDER = Path("data/quote_inbox")
REJECTED_FOLDER_NAME = "rejected"
HANDOFF_FILE_PATTERN = "*.json"


def create_inbox_folder(inbox_folder: Path) -> None:
    """Create the inbox folder when it does not exist, open to this user only: quotes carry customer data."""
    inbox_folder.mkdir(mode=0o700, parents=True, exist_ok=True)


def receive_waiting_quotes(store: QuoteStore, inbox_folder: Path, chat_id: int) -> None:
    """Store every whole quote file waiting in the folder, for this chat, in name order."""
    for handoff_path in sorted(inbox_folder.glob(HANDOFF_FILE_PATTERN)):
        receive_quote_file(store, handoff_path, chat_id)


def receive_quote_file(store: QuoteStore, handoff_path: Path, chat_id: int) -> None:
    """Store one quote file and then delete it; a file outside the contract is moved to rejected/ instead."""
    try:
        handoff = QuoteHandoff.model_validate_json(handoff_path.read_bytes())
    except ValidationError as validation_error:
        reject(handoff_path, validation_error)
        return
    quote_number = store.add(handoff, chat_id)
    if quote_number is None:
        LOGGER.info("%s: its e-mail already has a quote, so the file is only deleted", handoff_path.name)
    else:
        LOGGER.info("%s stored as quote %d", handoff_path.name, quote_number)
    handoff_path.unlink()


def reject(handoff_path: Path, validation_error: ValidationError) -> None:
    """Move a file that does not match the contract to rejected/, and log where it fails."""
    rejected_folder = handoff_path.parent / REJECTED_FOLDER_NAME
    rejected_folder.mkdir(mode=0o700, exist_ok=True)
    handoff_path.replace(rejected_folder / handoff_path.name)
    LOGGER.warning(
        "%s does not match the quote contract, moved to %s/: %s",
        handoff_path.name, REJECTED_FOLDER_NAME, failed_fields(validation_error),
    )


def failed_fields(validation_error: ValidationError) -> str:
    """List where the file fails and why, one field at a time, without the values."""
    problems = [field_problem(error) for error in validation_error.errors()]
    return "; ".join(problems)


def field_problem(error: ErrorDetails) -> str:
    """Write one failure as "where: kind of error", like "quote.lines.0.unit_price: greater_than"."""
    field_path = ".".join(str(part) for part in error["loc"]) or "file"
    return f"{field_path}: {error['type']}"
