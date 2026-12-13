# DimasAgent

Dimas is a Telegram assistant for the team of an electrical supply store. The staff ask in plain Portuguese about products, prices and stock, or send a photo or a PDF such as a quote, and Dimas looks everything up in the store's ERP (Bling, read-only) before answering. It can also list the stock by filter and open a ticket for the developer, as a GitHub issue.

## How it works

```
Telegram (long polling) → access check → photo or PDF read → agent: memory + LLM ⇄ tools → Telegram
```

1. **Waiting for messages:** the bot asks Telegram for new messages with long polling: the request stays open until a message arrives, so nothing listens on a port and no public URL is needed.
2. **Access:** only the Telegram users in an allowlist, in a private chat with the bot, get an answer. Anyone else is ignored, without an LLM call, and logged with their user id.
3. **The agent:** the LLM (through OpenRouter) gets the standing instructions, the recent turns of the chat's current conversation and the new message. It may call tools, see their results and call more, up to 6 rounds, before writing the answer. Every request asks the model for its maximum reasoning effort.
4. **Photos and PDFs:** a photo, or a JPEG, PNG or WebP image sent as a file, goes to the LLM as an image (the two models in `.env.example` read images). A PDF has its text extracted on the bot's own machine (pypdf) and goes as text, cut at 12,000 characters; a scanned PDF, with only pictures inside, gets a reply asking for photos of the pages instead. Any other file, a voice message or a sticker gets a short reply saying what Dimas understands, with no LLM call.
5. **Memory:** every turn is saved in a SQLite file, `data/memory/memory.db`, so a restart forgets nothing. A chat talks in conversations: one ends after 12 hours without messages, or with `/start` or `/novo`, and the next message starts another. The LLM gets only the current conversation, its newest whole turns up to a token limit (`MEMORY_TOKEN_LIMIT`); a turn is never split, because a tool result without the call that asked for it is refused by the API. What is saved of a turn:
   - the person's text, a PDF's text included, so later questions about it still work;
   - a note instead of an image: kept, it would cost its tokens again with every later message, and its base64 text, counted by characters, would push every older turn out;
   - the tool calls, each with a note instead of its result, so prices and stock are read again instead of reused, and far fewer tokens travel;
   - the answer.

   Earlier conversations stay in the file, and the LLM reaches them with `search_history`. Turns older than a year are deleted.
6. **Catalog:** the store's active products are kept in memory and read again every 30 minutes, between two polls. A search uses them only to find products, then reads price and stock fresh from Bling; the stock list (`list_stock`) uses the stock read with the catalog.

## Tools

| Tool | What it does |
|---|---|
| `search_products` | Finds active products by words of the name, brand or code. Every typed word must start a word of the product, in any order, ignoring accents, case and punctuation: `disj 20a` finds `DISJUNTOR 1P 20A C`, and `20a` does not find `120A`. Returns 15 per page, each with its current price and available stock. |
| `list_stock` | Lists active products by stock (in stock, out of stock, or all), optionally only those with some words matched like in the search, 50 per page in name order, with how many are in and out of stock. Reads the catalog in memory (at most 30 minutes old), so it costs no request to Bling; no prices, since those may be old there. |
| `get_product_details` | Every detail of one product: price, unit, brand, barcode, descriptions, NCM, available, physical and minimum stock, and where it is kept. |
| `search_history` | Searches what the person and Dimas said in the chat's earlier conversations, by words of the message or of the answer, matched like in the search. Only the chat of who asks; the newest 5 matches, with when they were said, each text cut at 1,500 characters. Prices and stock found there are old, so the LLM reads them again. |
| `open_ticket` | Opens an issue for the developer, signed by Dimas and never with anyone's name (who asked goes only to the local log). Only after the person confirms the title and description, and at most 5 per person per day. Optional: off when no GitHub token is set. |

Bling's own name filter only matches the start of the whole name (`20A` or a brand find nothing), which is why the search runs on the catalog in memory.

## Privacy and security

- **Allowlist:** only listed Telegram users, in private chats (in a group, others would read prices and stock). An empty list means nobody.
- **Read-only ERP:** GET requests only, through the bot's own private Bling app, which asks only for the two view scopes (products and stock). The tokens live in `data/bling/`, readable by their owner only and never committed.
- **No retention at the LLM:** every request demands a zero data retention (ZDR) provider running the model at bf16 or fp8 and supporting every parameter of the request (tools, reasoning). Only the configured models are used.
- **Conversations:** saved only on the bot's machine, in `data/memory/` (readable by its owner only, never committed), each chat searchable only by itself, and deleted after a year.
- **Photos and PDFs:** a photo goes to the LLM provider, under the same zero data retention rule. A PDF never leaves the machine whole: its text is extracted locally and only the text goes. Images over 5 MB and PDFs over 10 MB are refused, before downloading when Telegram tells the size.
- **Purchase data stays out:** cost price, purchase price and supplier never reach the LLM.
- **Tickets without names:** the issues may be public, so a ticket carries only the problem. Who asked for it goes to the local log, and the instructions forbid anyone's name or personal data in a ticket. The GitHub token is fine-grained, limited to Issues on that one repository.
- **Bot token never logged:** it travels inside the Telegram API URL, so the HTTP client's URL logging is off and Telegram errors name only the method or the file download that failed.
- **Spending limits:** 10 messages per minute per person, 6 LLM rounds per message, 5 tickets per day per person, a bounded conversation in each request, and pages of 15 products per search and 50 per stock list.
- **Container:** the image gets only `pyproject.toml`, `uv.lock`, `README.md` and `src/` (allowlist ignore file), runs as a user without root rights and publishes no port.

## Requirements

- Python 3.13 and [uv](https://docs.astral.sh/uv/)
- Docker with Compose (on macOS, [Colima](https://github.com/abiosoft/colima) works)
- An [OpenRouter](https://openrouter.ai) API key, ideally with a spending limit
- A private Bling app of its own (setup below)
- A Telegram bot, created with @BotFather
- Optional, for tickets: a GitHub repository and a fine-grained token

## Setup

```bash
uv sync
cp .env.example .env
```

Fill in `.env`:

| Variable | Meaning |
|---|---|
| `OPENROUTER_API_KEY` | OpenRouter API key |
| `CHAT_LLM_MODELS` | models in order of use, comma-separated; the next one is used only when the previous one fails |
| `MEMORY_TOKEN_LIMIT` | estimated tokens of the current conversation the LLM gets with each message |
| `BLING_CLIENT_ID`, `BLING_CLIENT_SECRET` | credentials of the bot's Bling app |
| `TELEGRAM_BOT_TOKEN` | the bot token from @BotFather |
| `TELEGRAM_ALLOWED_USER_IDS` | Telegram user ids allowed to talk to the bot, comma-separated |
| `GITHUB_TOKEN` | optional: fine-grained token for tickets |
| `GITHUB_ISSUES_REPO` | optional: the repository that gets the tickets, as `owner/name` |

### Bling

1. In Bling: Cadastro de aplicativos → Criar aplicativo → API, Privado.
2. Redirect link: `http://localhost:8765/callback`. Scopes: only **Produtos** and **Controle de Estoque**, the main boxes (view), none of the boxes under them (those write).
3. Copy the Client ID and Client Secret from "Informações do app" to `.env`.
4. Authorize once: `uv run python scripts/bling_authorize.py`. It opens the consent page and saves the tokens to `data/bling/bling_tokens.json`; from then on the bot renews them by itself.

Each app has its own chain of tokens: sharing one app's token file between two programs breaks one of them, because every renewal invalidates the previous refresh token.

### Telegram

1. In @BotFather: `/newbot`, then `/setjoingroups` → Disable.
2. To find a person's user id, start the bot with the id list empty and have the person send it any message: the log shows `ignored a message from user <id>`. Add the id to `TELEGRAM_ALLOWED_USER_IDS` and restart.

### Person prompts (optional)

`data/person_prompts.toml` adds, after the shared instructions, a part written for one Telegram user: who they are and how to talk to them. The rules stay the same for everyone. The file stays out of git (`data/` is ignored) because it names real people; without it, everyone gets the shared instructions.

```toml
[[person]]
name = "Ana"
telegram_user_id = 111111111
prompt = """
The person in this chat is Ana, the store manager. Call her by her name.
"""
```

Every entry needs a `telegram_user_id`. While the real one is unknown, put an invented one: it does nothing, since that id is not in `TELEGRAM_ALLOWED_USER_IDS`. Restart the bot after editing the file.

### GitHub tickets (optional)

1. Pick the repository that gets the tickets (it can be this project's own).
2. On GitHub: Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token. Repository access: only that repository. Permissions → Repository permissions → Issues: Read and write (Metadata: Read-only comes along by itself).
3. Put the token in `GITHUB_TOKEN` and the repository in `GITHUB_ISSUES_REPO`.

## Commands

Run from the project root.

| Command | What it does |
|---|---|
| `uv run pytest` | runs the tests (invented data, no network) |
| `uv run python scripts/bling_authorize.py` | authorizes the Bling app (first time, or when the log says the authorization was lost) |
| `uv run python scripts/chat_in_terminal.py` | talks to Dimas in the terminal, with the real Bling and LLM and no Telegram (its conversations go to `data/memory/terminal.db`, apart from the bot's) |
| `uv run dimasagent` | runs the bot on the machine |
| `docker compose -f deploy/compose.yaml up -d --build` | builds and starts the bot in a container |
| `docker compose -f deploy/compose.yaml logs -f` | follows the bot's log |
| `docker compose -f deploy/compose.yaml down` | stops the bot |

Only one copy of the bot may poll Telegram at a time: stop the container before running `uv run dimasagent`.

## Project layout

```
src/dimasagent/        what the container runs
  main.py                entry point: turns the log on, builds the bot and runs it
  settings.py            every setting: the environment (one class per outside service) and the fixed limits
  bot/                   bot_builder (builds everything), telegram_bot (the loop and what each message gets), rate_limiter
  llm/                   OpenRouter: messages, replies, client with model fallback
  bling/                 Bling: tokens, GET requests, catalog in memory, word search
  github/                issues
  telegram/              Bot API: long polling, sending, downloading files, incoming message shape
  attachments/           what people send: a photo becomes an image for the LLM, a PDF becomes text (extraction)
  tools/                 what the LLM may call, and the toolbox that validates and runs each call
  agent/                 instructions (shared, plus an optional part per person), conversations per chat (SQLite), LLM ⇄ tools loop
scripts/               development tools
tests/                 automated tests with invented data
deploy/                Dockerfile, its ignore file, compose.yaml
```

## License

All rights reserved. See [LICENSE](LICENSE).
