"""Entry point: turn the log on, build Dimas and run it until the process is stopped."""

import logging

from dimasagent.bot.bot_builder import build_bot


def main() -> None:
    """Turn the log on, build the bot and answer messages forever."""
    configure_logging()
    bot = build_bot()
    bot.run_forever()


def configure_logging() -> None:
    """Log to the console with the time, keeping the bot token and the PDF library's step-by-step chatter out."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # httpx logs every request URL at INFO, and Telegram URLs carry the bot token.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    # WeasyPrint logs every step of every quote PDF at INFO.
    logging.getLogger("weasyprint").setLevel(logging.WARNING)


if __name__ == "__main__":
    main()
