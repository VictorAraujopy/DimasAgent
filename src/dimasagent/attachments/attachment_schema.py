"""Shape of what the agent reads from a message with a file, and of the text read out of a PDF."""

from pydantic import BaseModel, ConfigDict


class ExtractedPdf(BaseModel):
    """The text read out of a PDF, how many pages it has, and whether the text was cut."""

    model_config = ConfigDict(frozen=True)

    # Empty when the pages are scanned pictures, with no text inside.
    text: str
    page_count: int
    was_cut: bool


class MessageForAgent(BaseModel):
    """What the agent reads from one message: the text, a PDF's text included, and the images to look at."""

    model_config = ConfigDict(frozen=True)

    text: str
    # Each image as a data URL ("data:image/jpeg;base64,..."), the way the chat API takes images.
    image_data_urls: tuple[str, ...]
