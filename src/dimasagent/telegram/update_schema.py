"""Shape of a message that reached the bot, read out of a Telegram update."""

from pydantic import BaseModel, ConfigDict

# Telegram's chat type for a one-to-one chat between a person and the bot.
PRIVATE_CHAT = "private"


class IncomingMessage(BaseModel):
    """Who wrote, in which chat, and what; text is None for a photo, sticker, voice..."""

    model_config = ConfigDict(frozen=True)

    chat_id: int
    is_private_chat: bool
    user_id: int
    user_name: str
    text: str | None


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
        text=message.get("text"),
    )
