# Деплой на Railway

## 1. GitHub
1. Создайте приватный репозиторий на github.com (кнопка New, Private).
2. Загрузите в него ВСЁ содержимое этой папки (не саму папку).
   Файл `.env` сюда не кладите: секреты задаются в Railway.

## 2. Railway
1. New Project → Deploy from GitHub repo → выберите репозиторий.
2. Railway подхватит `railway.json` и `Dockerfile`: сборка через Dockerfile, команда запуска задана в Dockerfile.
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

## 4. Мини-апп (приложение внутри Telegram)
1. Railway → сервис → Settings → Networking → Generate Domain. Скопируйте адрес, например `https://rko-production.up.railway.app`.
2. Variables → добавьте `WEBAPP_URL` = этот адрес (с https://).
3. Redeploy. В Telegram у вашего бота появится кнопка «Приложение» слева от поля ввода.
4. Открывать приложение нужно именно из Telegram: в браузере оно покажет «Доступ только владельцу».

## 5. Перенос данных с компьютера в бот
Если часть офферов и лидов добавлена в локальной базе (`data/rko_manager.db`):
1. Откройте Telegram Desktop, перетащите файл `rko_manager.db` в чат с ботом и отправьте как файл.
2. Бот объединит базу с текущей: добавит новые офферы, лиды и напоминания, дубли пропустит.
3. Перед объединением бот сохраняет резервную копию `rko_manager.backup.db` в томе `/app/data`.
Повторная отправка того же файла ничего не дублирует.
