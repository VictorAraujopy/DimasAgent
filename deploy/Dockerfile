# Image of the Telegram bot. Built from the project root by compose.yaml.
FROM python:3.13-slim

# Same uv as on the Mac, so uv.lock installs exactly the same versions.
COPY --from=ghcr.io/astral-sh/uv:0.12.19 /uv /bin/uv

# Compile .pyc at build time (faster start), copy instead of linking, keep no download cache in the image
# (it doubled the size of the dependencies), use the image's Python instead of downloading one, and print logs at once.
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1 \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1

# Pango lays out the quote PDFs (WeasyPrint), and Liberation Sans has Arial's measures, the font of the
# store's proposals. Its own layer, before the code: it is rebuilt only when this line changes.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 fonts-liberation \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Dependencies first: this layer is rebuilt only when pyproject.toml or uv.lock change.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev --no-install-project

COPY src ./src
RUN uv sync --locked --no-dev

# A user without root rights runs the bot.
RUN useradd --create-home --uid 1000 dimas
USER dimas

ENV PATH="/app/.venv/bin:$PATH"
CMD ["dimasagent"]
