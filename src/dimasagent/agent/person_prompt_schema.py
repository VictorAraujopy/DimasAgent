"""Shape of the local file with the part of the system prompt written for each person."""

from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator


class PersonPrompt(BaseModel):
    """The part of the system prompt written for one person, found by their Telegram user id."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(min_length=1)
    telegram_user_id: int = Field(gt=0)
    prompt: str = Field(min_length=1)


class PersonPromptFile(BaseModel):
    """The whole file: one [[person]] table per person."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    person: list[PersonPrompt]

    @model_validator(mode="after")
    def no_user_id_twice(self) -> Self:
        """Refuse a file that gives two prompts to the same Telegram user."""
        user_ids = [person.telegram_user_id for person in self.person]
        if len(user_ids) != len(set(user_ids)):
            raise ValueError("the same telegram_user_id appears in two [[person]] tables")
        return self
