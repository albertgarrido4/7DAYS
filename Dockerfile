FROM python:3.12-slim

WORKDIR /app

COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir .

# El histórico de hordas vive aquí; móntalo como volumen para que sobreviva al contenedor.
VOLUME ["/app/data"]
ENV DB_PATH=/app/data/bot.db

CMD ["python", "-m", "sevendays_bot"]
