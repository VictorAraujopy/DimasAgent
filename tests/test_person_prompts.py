"""Tests for reading the per-person prompts and joining them to the shared instructions, with invented files."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from dimasagent.agent.person_prompts import load_person_prompts
from dimasagent.agent.system_prompt import PERSON_SECTION_TITLE, SYSTEM_PROMPT, system_prompt_for

TWO_PEOPLE_FILE = '''
[[person]]
name = "Ana"
telegram_user_id = 111
prompt = """
The person in this chat is Ana.
"""

[[person]]
name = "Bruno"
telegram_user_id = 222
prompt = """
The person in this chat is Bruno.
"""
'''


def write_prompts_file(tmp_path: Path, file_content: str) -> Path:
    """Write an invented person prompts file in the test's own folder."""
    prompts_file = tmp_path / "person_prompts.toml"
    prompts_file.write_text(file_content)
    return prompts_file


def test_each_prompt_is_found_by_its_user_id(tmp_path: Path) -> None:
    """Each [[person]] table becomes user id -> prompt, without the line breaks around the text."""
    prompts_by_user_id = load_person_prompts(write_prompts_file(tmp_path, TWO_PEOPLE_FILE))

    assert prompts_by_user_id == {111: "The person in this chat is Ana.", 222: "The person in this chat is Bruno."}


def test_without_the_file_everyone_gets_only_the_shared_instructions(tmp_path: Path) -> None:
    """The file is optional."""
    assert load_person_prompts(tmp_path / "missing.toml") == {}


def test_the_same_user_id_twice_is_refused(tmp_path: Path) -> None:
    """Two prompts for one person would leave one of them unused without anyone noticing."""
    same_id_twice = '''
[[person]]
name = "Ana"
telegram_user_id = 111
prompt = "First."

[[person]]
name = "Another Ana"
telegram_user_id = 111
prompt = "Second."
'''
    with pytest.raises(ValidationError, match="appears in two"):
        load_person_prompts(write_prompts_file(tmp_path, same_id_twice))


def test_a_misspelled_key_is_refused_instead_of_ignored(tmp_path: Path) -> None:
    """A typo like telegram_id would otherwise leave the prompt waiting without anyone noticing."""
    misspelled_key = '''
[[person]]
name = "Ana"
telegram_id = 111
prompt = "Hi."
'''
    with pytest.raises(ValidationError, match="telegram_id"):
        load_person_prompts(write_prompts_file(tmp_path, misspelled_key))


def test_the_person_part_comes_after_the_shared_instructions() -> None:
    """A person with a prompt gets both parts; anyone else gets the shared instructions alone."""
    prompts_by_user_id = {111: "The person in this chat is Ana."}

    assert system_prompt_for(111, prompts_by_user_id) == f"{SYSTEM_PROMPT}\n\n{PERSON_SECTION_TITLE}\nThe person in this chat is Ana."
    assert system_prompt_for(222, prompts_by_user_id) == SYSTEM_PROMPT
