"""Hand a quote request typed in the chat to BudgetAgent: one JSON file per request in BudgetAgent's request folder.

The file is written under a temporary name and renamed when complete: a rename
inside one folder is atomic, so BudgetAgent never reads half a file, and it
only reads names ending in .json. It is readable by this user only, the same
uid as BudgetAgent's container. The folder belongs to BudgetAgent, which
creates it: when it is missing, QUOTE_REQUEST_DIR is wrong or BudgetAgent never
ran.
"""

from pathlib import Path

from dimasagent.quotes.chat_request_schema import ChatRequest

FILE_NAME_PREFIX = "request-"
TEMPORARY_SUFFIX = ".tmp"


def hand_to_budgetagent(chat_request: ChatRequest, request_folder: Path) -> Path:
    """Write the request into BudgetAgent's request folder, whole or not at all, and return the file's path."""
    if not request_folder.is_dir():
        raise FileNotFoundError(
            f"BudgetAgent's request folder {request_folder} does not exist: check QUOTE_REQUEST_DIR, and start BudgetAgent once to create it"
        )
    final_path = request_folder / f"{FILE_NAME_PREFIX}{chat_request.request_id}.json"
    temporary_path = final_path.with_name(final_path.name + TEMPORARY_SUFFIX)
    temporary_path.touch(mode=0o600)
    temporary_path.write_text(chat_request.model_dump_json(indent=2))
    temporary_path.replace(final_path)
    return final_path
