# For directories that check the server automatically. To use Saymix, run the installer: it has to be on the console's network.
FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim
WORKDIR /app
COPY . .
RUN uv sync --frozen --no-dev
ENV X32_HOST=192.168.1.50
CMD ["uv", "run", "--no-sync", "saymix"]
