FROM python:3.12-slim
WORKDIR /app
COPY server.py marketing.py turso.py ./
COPY public ./public
COPY seed ./seed
RUN mkdir -p /app/data
ENV DIPOWER_HOST=0.0.0.0 DIPOWER_PORT=8765 DIPOWER_DB=/app/data/dipower.sqlite3
EXPOSE 8765
CMD ["python", "server.py"]
