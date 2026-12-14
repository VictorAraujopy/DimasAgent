"""The store's own details for the quote header (name, address, CNPJ, logo), read from data/store/.

They stay out of the code because the repository is public: data/ is gitignored.
store_profile.json holds the text, written as the Bling proposal shows it, and
logo.png the image.
"""

import json
from pathlib import Path

from pydantic import BaseModel, ConfigDict

STORE_FOLDER = Path("data/store")
PROFILE_FILE_NAME = "store_profile.json"
LOGO_FILE_NAME = "logo.png"


class StoreProfile(BaseModel):
    """Everything the quote header shows about the store."""

    # A misspelled key in the JSON file stops the agent instead of leaving a blank in the header.
    model_config = ConfigDict(extra="forbid", frozen=True)

    legal_name: str
    street_address: str
    postal_code: str
    city: str
    state: str
    phone: str
    cnpj: str
    logo_png: bytes


def load_store_profile(store_folder: Path = STORE_FOLDER) -> StoreProfile:
    """Read the store's header text and logo; a missing file or field stops with its name."""
    profile_fields = json.loads((store_folder / PROFILE_FILE_NAME).read_text())
    logo_png = (store_folder / LOGO_FILE_NAME).read_bytes()
    return StoreProfile.model_validate(profile_fields | {"logo_png": logo_png})
