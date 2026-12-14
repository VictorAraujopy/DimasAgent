"""Turn what a person sent into what the agent reads: the text, plus the images to look at.

A photo goes to the LLM as an image. A PDF has its text extracted here
(extraction.py) and goes inside the text. Any other file, or one over the size
limit, is refused with a reply for the person, and costs no LLM call. Files come
from outside: the size Telegram announces is checked before downloading, and
the real size after. The messages of an album are read one by one and put
together: their texts, and all their images.
"""

import base64

from dimasagent.attachments.attachment_schema import ExtractedPdf, MessageForAgent
from dimasagent.attachments.extraction import MAX_PDF_TEXT_CHARACTERS, PdfNotReadError, extract_pdf_text
from dimasagent.settings import MAX_IMAGE_MEGABYTES, MAX_PDF_MEGABYTES, TelegramSettings
from dimasagent.telegram.telegram_api import download_file
from dimasagent.telegram.update_schema import IncomingMessage, SentFile

PDF_MIME_TYPE = "application/pdf"
# The image types the models read.
IMAGE_MIME_TYPES = {"image/jpeg", "image/png", "image/webp"}
BYTES_PER_MEGABYTE = 1024 * 1024

UNSUPPORTED_FILE_TEXT = "Esse tipo de arquivo eu ainda não leio. Me manda texto, foto ou PDF."
IMAGE_TOO_BIG_TEXT = f"Essa imagem é grande demais pra mim (até {MAX_IMAGE_MEGABYTES} MB). Manda como foto, que o Telegram reduz."
PDF_TOO_BIG_TEXT = f"Esse PDF é grande demais pra mim (até {MAX_PDF_MEGABYTES} MB)."
PDF_NOT_READ_TEXT = "Não consegui abrir esse PDF: ele pode estar protegido por senha ou com defeito."
PDF_WITHOUT_TEXT_TEXT = "Esse PDF não tem texto, parece imagem escaneada. Manda uma foto ou print das páginas, que eu leio."


class AttachmentRefusedError(RuntimeError):
    """The file sent cannot be read; the message is the reply for the person."""


def messages_for_agent(telegram_settings: TelegramSettings, sent_together: list[IncomingMessage]) -> MessageForAgent:
    """Return what the agent reads from messages sent at once (one, or an album): their texts together and every image."""
    read_messages = [message_for_agent(telegram_settings, message) for message in sent_together]
    texts = [read_message.text for read_message in read_messages if read_message.text]
    image_data_urls: list[str] = []
    for read_message in read_messages:
        image_data_urls.extend(read_message.image_data_urls)
    return MessageForAgent(text="\n\n".join(texts), image_data_urls=tuple(image_data_urls))


def message_for_agent(telegram_settings: TelegramSettings, message: IncomingMessage) -> MessageForAgent:
    """Return what the agent reads from a message: its text, a PDF's text added to it, or its photo as an image."""
    text = message.text or ""
    sent_file = message.sent_file
    if sent_file is None:
        return MessageForAgent(text=text, image_data_urls=())
    if sent_file.mime_type in IMAGE_MIME_TYPES:
        image_data_url = read_image(telegram_settings, sent_file)
        return MessageForAgent(text=text, image_data_urls=(image_data_url,))
    if sent_file.mime_type == PDF_MIME_TYPE:
        extracted_pdf = read_pdf(telegram_settings, sent_file)
        return MessageForAgent(text=text_with_pdf(text, sent_file.file_name, extracted_pdf), image_data_urls=())
    raise AttachmentRefusedError(UNSUPPORTED_FILE_TEXT)


def read_image(telegram_settings: TelegramSettings, sent_file: SentFile) -> str:
    """Download the image and write it as a data URL, the way the chat API takes images."""
    image_content = download_within_limit(telegram_settings, sent_file, MAX_IMAGE_MEGABYTES, IMAGE_TOO_BIG_TEXT)
    encoded_image = base64.b64encode(image_content).decode("ascii")
    return f"data:{sent_file.mime_type};base64,{encoded_image}"


def read_pdf(telegram_settings: TelegramSettings, sent_file: SentFile) -> ExtractedPdf:
    """Download the PDF and extract its text; refuse it when it cannot be opened or has no text."""
    pdf_content = download_within_limit(telegram_settings, sent_file, MAX_PDF_MEGABYTES, PDF_TOO_BIG_TEXT)
    try:
        extracted_pdf = extract_pdf_text(pdf_content)
    except PdfNotReadError as not_read_error:
        raise AttachmentRefusedError(PDF_NOT_READ_TEXT) from not_read_error
    if not extracted_pdf.text:
        raise AttachmentRefusedError(PDF_WITHOUT_TEXT_TEXT)
    return extracted_pdf


def download_within_limit(
    telegram_settings: TelegramSettings, sent_file: SentFile, max_megabytes: int, refusal_text: str
) -> bytes:
    """Download the file, refusing it over the limit: before downloading when Telegram tells the size, after otherwise."""
    max_bytes = max_megabytes * BYTES_PER_MEGABYTE
    if sent_file.file_size is not None and sent_file.file_size > max_bytes:
        raise AttachmentRefusedError(refusal_text)
    file_content = download_file(telegram_settings, sent_file.file_id)
    if len(file_content) > max_bytes:
        raise AttachmentRefusedError(refusal_text)
    return file_content


def text_with_pdf(text: str, file_name: str, extracted_pdf: ExtractedPdf) -> str:
    """Put the PDF's text after the person's words, saying which file it is and whether it was cut."""
    parts: list[str] = []
    if text:
        parts.append(text)
    parts.append(f'[PDF "{file_name}", {extracted_pdf.page_count} pages. Its text:]')
    parts.append(extracted_pdf.text)
    if extracted_pdf.was_cut:
        parts.append(f"[The PDF goes on: only its first {MAX_PDF_TEXT_CHARACTERS} characters are above.]")
    return "\n\n".join(parts)
