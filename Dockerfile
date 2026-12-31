# Single-container public demo: Next.js on $PORT, FastAPI on loopback behind /api.
FROM node:20-bookworm-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
ENV NEXT_PUBLIC_API_URL=/api API_PROXY_TARGET=http://127.0.0.1:8000 NEXT_OUTPUT=standalone
RUN npm run build

FROM python:3.12-slim
WORKDIR /app
RUN pip install --no-cache-dir uv
COPY --from=web /usr/local/bin/node /usr/local/bin/node
COPY backend ./backend
RUN cd backend && uv pip install --system --no-cache -e .
COPY scripts ./scripts
COPY configs ./configs
COPY site ./site
COPY results ./results
COPY ledger ./ledger
COPY data ./data
COPY --from=web /web/.next/standalone ./web
COPY --from=web /web/.next/static ./web/.next/static
COPY deploy/start.sh ./start.sh
ENV REPLAY_MODE=true PORT=3000
EXPOSE 3000
CMD ["bash", "/app/start.sh"]
