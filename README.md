# DimasAgent

Dimas is a Telegram assistant for the team of an electrical supply store. The staff ask in plain Portuguese about products, prices and stock, or send a photo or a PDF such as a quote, and Dimas looks everything up in the store's ERP (Bling) before answering. It can also create, change and delete products in Bling, always after the person answers "sim" to the list of what will change, list the stock by filter, and open a ticket for the developer, as a GitHub issue. It also delivers the customer quotes that BudgetAgent, the store's quote agent, builds from e-mails: the PDF, with a spreadsheet of where its online prices were seen, goes to one person, who can then ask Dimas to read the quote or change it. Anyone on the team can also list items in the chat and get a quote built the same way, back in that chat.

## How it works

```
Telegram (long polling) → access check → photo or PDF read → agent: memory + LLM ⇄ tools → Telegram
between polls: BudgetAgent's quote files → quote store → PDF + spreadsheet of sources, in one message → Telegram
build_quote: items listed in the chat → BudgetAgent's request folder → BudgetAgent prices them → quote files, as above
```

1. **Waiting for messages:** the bot asks Telegram for new messages with long polling: the request stays open until a message arrives, so nothing listens on a port and no public URL is needed.
2. **Access:** only the Telegram users in an allowlist, in a private chat with the bot, get an answer. Anyone else is ignored, without an LLM call, and logged with their user id.
3. **The agent:** the LLM (through OpenRouter) gets the standing instructions, the recent turns of the chat's current conversation and the new message. It may call tools, see their results and call more, up to 6 rounds, before writing the answer. Every request asks the model for its maximum reasoning effort.
4. **Photos and PDFs:** a photo, or a JPEG, PNG or WebP image sent as a file, goes to the LLM as an image (the two models in `.env.example` read images). A PDF has its text extracted on the bot's own machine (pypdf) and goes as text, cut at 12,000 characters; a scanned PDF, with only pictures inside, gets a reply asking for photos of the pages instead. Any other file, a voice message or a sticker gets a short reply saying what Dimas understands, with no LLM call. Photos and files sent together (an album) reach the bot as separate messages, and Telegram never mixes photos and files in one album; so when a message of an album arrives, the bot polls again, waiting up to 2 s each time, until nothing more of an album comes, and answers once for everything the chat sent in that wait, with every photo and every PDF's text.
5. **Memory:** every turn is saved in a SQLite file, `data/memory/memory.db`, so a restart forgets nothing. A chat talks in conversations: one ends after 12 hours without messages, or with `/start` or `/novo`, and the next message starts another. The LLM gets only the current conversation, its newest whole turns up to a token limit (`MEMORY_TOKEN_LIMIT`); a turn is never split, because a tool result without the call that asked for it is refused by the API. What is saved of a turn:
   - the person's text, a PDF's text included, so later questions about it still work;
   - a note instead of an image: kept, it would cost its tokens again with every later message, and its base64 text, counted by characters, would push every older turn out;
   - the tool calls, each with a note instead of its result, so prices and stock are read again instead of reused, and far fewer tokens travel; an error stays as it was, since it is short and never gets old, and the tools that write in Bling look for it (below);
   - the answer.

   Earlier conversations stay in the file, and the LLM reaches them with `search_history`. Turns older than a year are deleted.
6. **Catalog:** the store's active products are kept in memory and read again every 30 minutes, and right after Dimas writes a product, always between two polls. A search uses them only to find products, then reads price and stock fresh from Bling; the stock list (`list_stock`) uses the stock read with the catalog.
7. **Quotes:** between two polls, in the same loop, Dimas takes the quotes BudgetAgent dropped in its inbox folder and delivers each e-mail's quote to the person set in `QUOTE_RECIPIENT_USER_ID`, and each quote asked for with `build_quote` back to the chat that asked (below).

## Tools

| Tool | What it does |
|---|---|
| `search_products` | Finds active products by words of the name, brand or code. Every typed word must start a word of the product, in any order, ignoring accents, case and punctuation: `disj 20a` finds `DISJUNTOR 1P 20A C`, and `20a` does not find `120A`. Returns 15 per page, each with its current price and available stock. |
| `list_stock` | Lists active products by stock (in stock, out of stock, or all), optionally only those with some words matched like in the search, 50 per page in name order, with how many are in and out of stock. Reads the catalog in memory (at most 30 minutes old), so it costs no request to Bling; no prices, since those may be old there. |
| `list_inactive_products` | Lists the inactive products (out of sale, still in Bling), read from Bling at the moment, optionally only those with some words, 50 per page in name order: the list for a clean-up. |
| `get_product_details` | Every detail of one product: price, unit, brand, barcode, descriptions, NCM, available, physical and minimum stock, and where it is kept. |
| `create_products` | Creates up to 20 products, each simple and active, with the fields given. Refuses a product whose name or code Bling already has, in any situation. |
| `update_products` | Changes up to 20 products; only the fields given change. The list shows each field from its value now to the new one. |
| `delete_products` | Deletes up to 20 products for good, then sends the person a spreadsheet (.xlsx) of what was deleted, as Bling had it. |
| `search_history` | Searches what the person and Dimas said in the chat's earlier conversations, by words of the message or of the answer, matched like in the search. Only the chat of who asks; the newest 5 matches, with when they were said, each text cut at 1,500 characters. Prices and stock found there are old, so the LLM reads them again. |
| `read_quote` | Reads a customer quote delivered to the chat: numbered lines with prices, totals and the items left without price. By number, by words of the sender, subject or items, or the newest. Never what an item costs the store, nor the customer's e-mail address, CNPJ or address. |
| `change_quote` | Changes a quote, up to 20 changes in one call: a price, a quantity, a description, taking a line out, putting a line in, pricing an item left without price. No "sim" needed (below). Saves a new revision and sends its PDF and the list of what changed. |
| `send_quote_pdf` | Sends a quote's PDF again, in its current revision or an older one. |
| `build_quote` | Builds a new quote from up to 30 items the person lists in the chat. Dimas searches nothing itself: it hands the items to BudgetAgent, which prices them as it does an e-mail's, and the quote arrives in the chat a few minutes later like any other (below). Optional: off when `QUOTE_REQUEST_DIR` is not set. |
| `open_ticket` | Opens an issue for the developer, signed by Dimas and never with anyone's name (who asked goes only to the local log). Only after the person confirms the title and description, and at most 5 per person per day. Optional: off when no GitHub token is set. |

Bling's own name filter only matches the start of the whole name (`20A` or a brand find nothing), which is why the search runs on the catalog in memory.

### Changing products

Every change takes two calls of the same tool. With `confirmed=false` the tool reads the products and returns the list of what will change, in Portuguese, which Dimas sends as it is; nothing is written. With `confirmed=true` the tool writes only when two things hold, and the LLM writes neither:

1. the person's message is just "sim" (case, spaces and a final period do not matter; "sim, mas..." is not a yes). The text comes from Telegram, set by the code;
2. the turn right before it, read from the chat's memory, called the same tool, unconfirmed, with the same arguments, and got the list back, not an error.

So the "sim" counts only as the answer right after that list: a later one, one in a new conversation, or one to a different list writes nothing, and the LLM gets an error telling it to show the list again. Nothing is kept between the two calls besides the conversation itself. Each product is written on its own: when Bling refuses one, the others still go, and the person gets Bling's reason. A repeated confirmed call is harmless: an update writes the same values, a deleted product is no longer found, and a creation finds the product it already created.

What Dimas may write is a fixed list of fields that make sense in a chat (name, code, price, unit, brand, barcodes, descriptions, notes, weights, dimensions in centimeters, volumes, items per box, minimum and maximum stock, stock location, NCM, CEST, origin, condition, free shipping). Stock balances, cost and purchase prices, orders, variations and images stay out. Deleting takes two requests, because Bling only removes a product already in its "excluído" situation.

### Quotes from BudgetAgent

BudgetAgent reads the store's quote requests by e-mail and prices them; Dimas prints and delivers them. The two meet in a folder: BudgetAgent writes one JSON file per e-mail into `data/quote_inbox/`, under a temporary name renamed when complete, so a file is never read half written. Between two polls Dimas:

1. checks each file against the contract (`quotes/handoff_schema.py` and `quotes/quote_schema.py`, copies of BudgetAgent's) and keeps it in `data/quotes/quotes.db`, then deletes the file. A file that does not match is deleted, and the log names the failing fields, never their values. The same request is never stored twice;
2. numbers the quote in a sequence that never repeats (AG-1, AG-2...) and prints the PDF in the layout of the store's proposals (`quotes/templates/`, WeasyPrint). When the quote has online lines, it also builds a spreadsheet (`Fontes AG-12.xlsx`) of where each online price was seen, for buying the items: one row per online line, numbered like the PDF, with the store, the listing's whole title and link, its price, how many to buy, what buying costs and what the quote sells it for, then a row of totals;
3. sends both to the quote's chat in one message, under one caption: the total, who asked and when, the e-mail's subject, "Abrir o e-mail" with the link that opens it in the store's Gmail behind those words (for a quote asked for in the chat, only "Pedido feito aqui no chat" and when), the items left without price and, last, how many products of the online search are in the spreadsheet, with the markup added to the price seen, and that the rest came from the store's catalog, when it did. When every price came from the store's catalog, only the PDF goes, and the caption's last line says so. The files and the caption are built by the code and go straight to Telegram. From then on the quote is delivered, and a short note in that chat's memory, naming only the sender's domain, lets the conversation know it exists.

The quote is marked delivered as soon as Telegram takes the message. When the send fails nothing is marked, and the next loop sends the whole message again: nothing is lost, and a quote already in the chat never comes again, unless Dimas stops right between sending it and marking it. While Telegram keeps failing, the quotes after the failing one wait too, and the log says why on every loop.

### Quotes asked for in the chat

With `build_quote`, the person lists the items ("monta um orçamento de 10 lâmpadas tubulares e 5 disjuntores 20A") and the LLM sends them in one call. Dimas records the request with the chat that made it, writes the items as one JSON file into BudgetAgent's request folder (`QUOTE_REQUEST_DIR`, the contract in `quotes/chat_request_schema.py`), and answers at once. BudgetAgent searches the store's catalog, then the internet for what the catalog lacks, and hands the quote back through the inbox folder with the request's id; Dimas stores it, numbered like the others, and delivers it to the chat that asked. A quote for a request never made here has no chat to go to: it is deleted, and the log says so. When the quote has not come 15 minutes after the request, the chat is told once, and so is its memory; a quote that comes later is still delivered. Each item the catalog lacks spends one search of BudgetAgent's SerpApi plan, hence the limit of 30 items.

### Changing a quote

Changing a quote needs no "sim": nothing leaves the chat, every revision is kept, and the person gets the revised PDF ("AG-12 rev. 2") with the list of changes, each from its old value to the new one and the total before and after, to check what the LLM understood. Line numbers are those of the revision the changes start from. A price set by hand marks the line as such.

## Privacy and security

- **Allowlist:** only listed Telegram users, in private chats (in a group, others would read prices and stock). An empty list means nobody.
- **ERP writes only after a yes:** the bot's own private Bling app asks to view products and stock, and to create, edit and delete products; nothing else. A write happens only after the person's "sim" to that same list (above), and each one goes to the local log with who asked. The tokens live in `data/bling/`, readable by their owner only and never committed.
- **Spreadsheets:** built in memory and never saved on disk; text in a cell (product names, listing titles from the internet) is always written as text, so it never runs as a formula. The one of deleted products goes only to the person who deleted them, the one of a quote's sources only to the quote's recipient.
- **No retention at the LLM:** every request demands a zero data retention (ZDR) provider running the model at bf16 or fp8 and supporting every parameter of the request (tools, reasoning). Only the configured models are used.
- **Conversations:** saved only on the bot's machine, in `data/memory/` (readable by its owner only, never committed), each chat searchable only by itself, and deleted after a year.
- **Photos and PDFs:** a photo goes to the LLM provider, under the same zero data retention rule. A PDF never leaves the machine whole: its text is extracted locally and only the text goes. Images over 5 MB and PDFs over 10 MB are refused, before downloading when Telegram tells the size.
- **Purchase data stays out:** cost price, purchase price and supplier never reach the LLM. Where an online price was seen, and so what the store would pay, goes from the code straight to the quote's recipient: never to the LLM nor into the memory.
- **Quotes:** only one person gets the e-mail quotes, and must be in the allowlist, or Dimas does not start; a quote asked for in the chat goes only to the chat that asked. The quote tools see only the quotes delivered to the chat of who asks. The LLM reads the sender's domain, never the customer's e-mail address, CNPJ or address, which only the PDF and its caption carry. The quotes live in `data/quotes/` and the inbox in `data/quote_inbox/`, readable by their owner only and never committed, and are deleted after a year. Text that comes from outside (subjects, item descriptions) is escaped before it becomes HTML, and only https links become links, in the caption and in the spreadsheet.
- **Tickets without names:** the issues may be public, so a ticket carries only the problem. Who asked for it goes to the local log, and the instructions forbid anyone's name or personal data in a ticket. The GitHub token is fine-grained, limited to Issues on that one repository.
- **Bot token never logged:** it travels inside the Telegram API URL, so the HTTP client's URL logging is off and Telegram errors name only the method or the file download that failed.
- **Spending limits:** 10 messages per minute per person (an album counts as one), 6 LLM rounds per message, 5 tickets per day per person, 20 products per change, 20 changes per quote revision, a bounded conversation in each request, and pages of 15 products per search and 50 per stock list.
- **Container:** the image gets only `pyproject.toml`, `uv.lock`, `README.md` and `src/` (allowlist ignore file), runs as a user without root rights and publishes no port.

## Requirements

- Python 3.13 and [uv](https://docs.astral.sh/uv/)
- Pango, for the quote PDFs: the container has it; on macOS, `brew install pango`, and since uv's Python does not look in Homebrew's folder, `export DYLD_FALLBACK_LIBRARY_PATH=/opt/homebrew/lib` before `uv run` (in the shell profile and in the IDE's run settings)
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
| `QUOTE_RECIPIENT_USER_ID` | optional: the Telegram user id that gets BudgetAgent's quotes; it must be in `TELEGRAM_ALLOWED_USER_IDS`. Empty: quotes off |
| `QUOTE_REQUEST_DIR` | optional: BudgetAgent's folder for the quote requests typed in the chat (`data/chat_requests/` inside BudgetAgent), relative to this project's root. Empty: `build_quote` off |

### Bling

1. In Bling: Cadastro de aplicativos → Criar aplicativo → API, Privado.
2. Redirect link: `http://localhost:8765/callback`. Scopes: **Produtos** (the main box, to view) with **Gerenciar Produtos** and **Exclusão de Produtos** under it, and **Controle de Estoque** (the main box only). Leave out every other box, images and variations included. Changing the scopes later revokes the app's tokens: authorize again.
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

### Quotes (optional)

1. Put the store's header in `data/store/` (ignored by git, like all of `data/`): `store_profile.json` with `legal_name`, `street_address`, `postal_code`, `city`, `state`, `phone` and `cnpj`, written as the PDF should show them, and the logo as `logo.png`.
2. Set `QUOTE_RECIPIENT_USER_ID` and start Dimas once: it creates `data/quote_inbox/`.
3. Point BudgetAgent's `QUOTE_INBOX_DIR` at that folder.
4. For `build_quote`, set `QUOTE_REQUEST_DIR` to BudgetAgent's `data/chat_requests/`, which BudgetAgent creates when it starts. In Docker, compose mounts it from `../BudgetAgent/data/chat_requests` (BudgetAgent beside this project) and sets the path inside the container.

In Docker, a change in `.env` takes effect with `up -d`, which recreates the container; `restart` keeps the old environment.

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
  spreadsheet.py         what every spreadsheet it sends needs: rows written as text, the file built in memory
  bot/                   bot_builder (builds everything), telegram_bot (the loop and what each message gets), rate_limiter
  llm/                   OpenRouter: messages, replies, client with model fallback
  bling/                 Bling: tokens, requests (read, create, change, delete), catalog in memory, word search
  github/                issues
  telegram/              Bot API: long polling, sending messages and files, downloading files, incoming message shape
  attachments/           what people send: a photo becomes an image for the LLM, a PDF becomes text (extraction)
  tools/                 what the LLM may call, and the toolbox that validates and runs each call
  agent/                 instructions (shared, plus an optional part per person), conversations per chat (SQLite), LLM ⇄ tools loop
  quotes/                BudgetAgent's quotes: contract copies, inbox folder, requests typed in the chat, store (SQLite), changes, PDF (template + WeasyPrint), spreadsheet of sources, texts, delivery
scripts/               development tools
tests/                 automated tests with invented data
deploy/                Dockerfile, its ignore file, compose.yaml
```

## License

All rights reserved. See [LICENSE](LICENSE).
