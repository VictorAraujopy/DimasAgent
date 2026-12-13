"""Shape of an issue the agent opened on GitHub."""

from pydantic import BaseModel, ConfigDict


class CreatedIssue(BaseModel):
    """The issue's number in the repository and its link."""

    model_config = ConfigDict(frozen=True)

    number: int
    url: str
