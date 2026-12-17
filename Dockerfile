# The API (api/) over the agent. Built by compose.yaml; see README "Run with Docker".
# No secret and no document text goes into the image (.dockerignore): keys come from .env at run time, and the
# documents are downloaded on the first start into the mounted ./data.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TIKTOKEN_CACHE_DIR=/opt/tiktoken \
    HOME=/tmp

WORKDIR /app
COPY requirements.txt .
# the tokenizer is downloaded once here, so a running container needs no download for it
RUN pip install -r requirements.txt \
 && python -c "import tiktoken; tiktoken.get_encoding('cl100k_base')" \
 && chmod -R a+rX /opt/tiktoken

COPY . .

EXPOSE 8000
ENTRYPOINT ["docker/entrypoint.sh"]
# one worker: background jobs live in this process (README "Background jobs"). On SIGTERM uvicorn waits 8 s
# (inside Docker's default 10 s before SIGKILL) for running requests and jobs, then cancels them: a cancelled job
# marks itself "interrupted"
CMD ["uvicorn", "api.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", \
     "--timeout-graceful-shutdown", "8"]
