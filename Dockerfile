FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN mkdir -p /app/data
# При первом старте, если в томе /app/data нет базы, берём стартовую копию из seed/
CMD ["sh", "-c", "[ -f /app/data/rko_manager.db ] || cp /app/seed/rko_manager.db /app/data/rko_manager.db; exec python -m app.main"]
