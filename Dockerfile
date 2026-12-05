# Get python images and uv binaries
FROM python:3.14-slim
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/


COPY . /app
WORKDIR /app

# set up venv and make it discoverable
RUN uv sync --no-dev
ENV PATH="/app/.venv/bin:$PATH"
ENV PYTHONPATH="/app/src"
ENV FLASK_APP="app:create_app"

EXPOSE 5050
CMD ["uv", "run", "--no-sync", "python", "src/run.py"]
