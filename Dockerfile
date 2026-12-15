FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN mkdir -p /app/data
# Never seed a fresh persistent volume before authenticated recovery.
CMD ["sh","-c","if [ -z \"$RKO_RESTORE_PAYLOAD\" ] && [ -z \"$RAILWAY_VOLUME_MOUNT_PATH\" ] && [ ! -f /app/data/rko_manager.db ]; then cp /app/seed/rko_manager.db /app/data/rko_manager.db; fi; exec python -m app.main"]
