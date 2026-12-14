"""Tests for reading the store's header details, from an invented store in the test's own folder."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from dimasagent.quotes.store_profile import LOGO_FILE_NAME, PROFILE_FILE_NAME, load_store_profile

STORE_FIELDS = {
    "legal_name": "Loja Exemplo Ltda",
    "street_address": "Rua Exemplo, 10",
    "postal_code": "01234567",
    "city": "Cidade Exemplo",
    "state": "SP",
    "phone": "(11) 0000-0000",
    "cnpj": "12.345.678/0001-90",
}


def store_folder_with(tmp_path: Path, fields: dict[str, str]) -> Path:
    """Write an invented store profile and logo into the test's folder."""
    (tmp_path / PROFILE_FILE_NAME).write_text(json.dumps(fields))
    (tmp_path / LOGO_FILE_NAME).write_bytes(b"fake png bytes")
    return tmp_path


def test_load_store_profile_reads_the_text_and_the_logo(tmp_path: Path) -> None:
    store_profile = load_store_profile(store_folder_with(tmp_path, STORE_FIELDS))

    assert store_profile.legal_name == "Loja Exemplo Ltda"
    assert store_profile.logo_png == b"fake png bytes"


def test_misspelled_field_stops_the_load(tmp_path: Path) -> None:
    misspelled_fields = STORE_FIELDS | {"phnoe": "(11) 0000-0000"}

    with pytest.raises(ValidationError):
        load_store_profile(store_folder_with(tmp_path, misspelled_fields))


def test_missing_logo_stops_the_load(tmp_path: Path) -> None:
    (tmp_path / PROFILE_FILE_NAME).write_text(json.dumps(STORE_FIELDS))

    with pytest.raises(FileNotFoundError):
        load_store_profile(tmp_path)
