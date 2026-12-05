# Деплой на Railway

## 1. GitHub
1. Создайте приватный репозиторий на github.com (кнопка New, Private).
2. Загрузите в него ВСЁ содержимое этой папки (не саму папку).
   Файл `.env` сюда не кладите: секреты задаются в Railway.

## 2. Railway
1. New Project → Deploy from GitHub repo → выберите репозиторий.
2. Railway подхватит `railway.json` и `Dockerfile`: сборка через Dockerfile, команда запуска `python -m app.main`.
3. Вкладка Variables → добавьте:
   - BOT_TOKEN = токен от @BotFather
   - OWNER_TELEGRAM_ID = ваш numeric ID
   - DATABASE_URL = sqlite+aiosqlite:////app/data/rko_manager.db
   - TIMEZONE = Europe/Moscow
   - TOKENFAST_API_KEY = ключ (по желанию, без него ИИ отключён)
   - TOKENFAST_BASE_URL = https://tokenfast.click/v1
   - TOKENFAST_MODEL = qwen3.8-flash
4. Вкладка Settings → Volumes → New Volume, mount path: /app/data.
   Без тома база очищается при каждом деплое.
5. Deploy. Смотрите вкладку Deployments → Logs.

## 3. Перенос текущих данных (необязательно)
Если нужна существующая база с компьютера, загрузите `data/rko_manager.db`
через Railway CLI в том `/app/data` или начните с пустой базы.
