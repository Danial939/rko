# Pinned MIT-licensed public research engine; fetch only its Python scripts.
FROM python:3.12-slim AS last30days
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*
RUN git init /last30days-src \
    && git -C /last30days-src remote add origin https://github.com/mvanhorn/last30days-skill.git \
    && git -C /last30days-src config core.hooksPath /dev/null \
    && git -C /last30days-src sparse-checkout init --cone \
    && git -C /last30days-src sparse-checkout set skills/last30days/scripts \
    && git -C /last30days-src fetch --depth=1 --filter=blob:none origin 6f07341cf39f934bb44383212801395f7d64ab4a \
    && git -C /last30days-src checkout --detach FETCH_HEAD \
    && test "$(git -C /last30days-src rev-parse HEAD)" = 6f07341cf39f934bb44383212801395f7d64ab4a

FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY --from=last30days /last30days-src/skills/last30days/scripts /opt/last30days/scripts
COPY --from=last30days /last30days-src/LICENSE /opt/last30days/LICENSE
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN mkdir -p /app/data
# Production uses the persistent Railway volume; never bundle a CRM database.
CMD ["python", "-m", "app.main"]
