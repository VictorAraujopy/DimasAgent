"""Shape of a message that reached the bot, read out of a Telegram update.

A message brings text, or a photo or document with an optional caption. The
caption is read as the text. The file is only described here (id, name, type,
size): its content is downloaded apart, when the bot decides to read it. The
photos of an album come as separate messages that share a media_group_id.
"""

from pydantic import BaseModel, ConfigDict

# Telegram's chat type for a one-to-one chat between a person and the bot.
PRIVATE_CHAT = "private"
# Telegram sends every photo as JPEG.
PHOTO_MIME_TYPE = "image/jpeg"


class SentFile(BaseModel):
    """A photo or document attached to a message, the way Telegram describes it."""

    model_config = ConfigDict(frozen=True)

    file_id: str
    # Empty for a photo, which has no name.
    file_name: str
    mime_type: str
    # In bytes; Telegram may leave it out.
    file_size: int | None


class IncomingMessage(BaseModel):
    """Who wrote, in which chat, the text (or a file's caption) and the file; both None for a sticker, voice..."""

    model_config = ConfigDict(frozen=True)

    chat_id: int
    is_private_chat: bool
    user_id: int
    user_name: str
    text: str | None
    sent_file: SentFile | None = None
    # Shared by the messages of one album (photos sent together); None outside an album.
    media_group_id: str | None = None


def incoming_message_from(update: dict) -> IncomingMessage | None:
    """Read the message out of an update; None when the update carries no message from a person."""
    message = update.get("message")
    if message is None or "from" not in message:
        return None
    return IncomingMessage(
        chat_id=message["chat"]["id"],
        is_private_chat=message["chat"]["type"] == PRIVATE_CHAT,
        user_id=message["from"]["id"],
        user_name=message["from"].get("first_name", ""),
        # A photo or document carries its words as a caption instead of text.
        text=message.get("text", message.get("caption")),
        sent_file=sent_file_from(message),
        media_group_id=message.get("media_group_id"),
    )


def belongs_to_album(update: dict) -> bool:
    """Tell whether an update carries a message of an album, without failing on an update of any other shape."""
    message = update.get("message") or {}
    return message.get("media_group_id") is not None


def sent_file_from(message: dict) -> SentFile | None:
    """Describe the photo or document of a message; a photo comes in several sizes, the largest last."""
    if "photo" in message:
        largest_photo = message["photo"][-1]
        return SentFile(
            file_id=largest_photo["file_id"],
            file_name="",
            mime_type=PHOTO_MIME_TYPE,
            file_size=largest_photo.get("file_size"),
        )
    if "document" in message:
        document = message["document"]
        return SentFile(
            file_id=document["file_id"],
            file_name=document.get("file_name", ""),
            mime_type=document.get("mime_type", ""),
            file_size=document.get("file_size"),
        )
    return None
