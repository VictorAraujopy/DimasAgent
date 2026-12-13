"""Read, from a local file, the part of the system prompt written for each person.

The file names real people, so it lives in data/ (gitignored) and never in the
code. A person without an entry in it gets only the shared instructions.
"""

import logging
import tomllib
from pathlib import Path

from dimasagent.agent.person_prompt_schema import PersonPromptFile

LOGGER = logging.getLogger(__name__)
# Same relative path on the Mac and in the container, which mounts data/ at the same place.
PERSON_PROMPTS_FILE = Path("data/person_prompts.toml")


def load_person_prompts(prompts_file: Path = PERSON_PROMPTS_FILE) -> dict[int, str]:
    """Return each person's prompt by Telegram user id; nothing when the file does not exist."""
    if not prompts_file.exists():
        LOGGER.info("no %s: everyone gets only the shared instructions", prompts_file)
        return {}
    file_tables = tomllib.loads(prompts_file.read_text())
    person_prompt_file = PersonPromptFile.model_validate(file_tables)
    prompts_by_user_id: dict[int, str] = {}
    for person in person_prompt_file.person:
        prompts_by_user_id[person.telegram_user_id] = person.prompt.strip()
    LOGGER.info("person prompts in use: %d", len(prompts_by_user_id))
    return prompts_by_user_id
