FROM python:3.12-slim
WORKDIR /app
RUN pip install --no-cache-dir uv
COPY backend/pyproject.toml backend/uv.lock backend/README.md ./backend/
COPY backend/hindsight ./backend/hindsight
COPY scripts ./scripts
COPY configs ./configs
COPY site ./site
WORKDIR /app/backend
RUN uv pip install --system --no-cache -e .
CMD ["uvicorn", "hindsight.api.app:app", "--host", "0.0.0.0", "--port", "8000"]
