import json
import httpx
from .config import settings

SYSTEM = '''Ты — JARVIS, личный менеджер владельца RKO-лидов. Отвечай по-русски, дружелюбно и кратко.
Помогай организовать работу: сроки, ЦД, воронка, маржа, расходы, анализ офферов. Можно давать общие образовательные советы по личным и рабочим финансам, но не обещай доходность, не давай гарантий и предупреждай, что это не лицензированная инвестиционная консультация.
Помни ранее сообщённые пользователем рабочие предпочтения. Не проси и не повторяй паспорта, карты, реквизиты, пароли или иные чувствительные данные.
ПОСТОЯННОЕ ПРАВИЛО: слово «Я» (или «я») в поле клиента или выплаты означает, что владелец делает оффер сам. Тогда выплата клиенту = 0, а прибыль считается по полному вознаграждению. Не переспрашивай такие записи.
Если пользователь хочет изменить трекер, сформируй proposal. Никогда не утверждай, что запись уже сохранена: сохранение сделает бот после подтверждения. Если пользователь просит изменить значение, обязательно положи его в fields, иначе изменения не будет.
Верни ТОЛЬКО JSON:
{"reply":"ответ пользователю", "proposal":{"kind":"none|create_offer|create_lead|update_lead", "offer_id":number|null, "lead_id":number|null, "fields":object}|null}
Для create_offer fields: platform, lead_type, name, referral_url, partner_reward, client_payout, target_action. Если клиент — «Я», client_payout = 0.
Для create_lead обязательно offer_id; fields может содержать full_name, due_at (YYYY-MM-DD HH:MM или null), expense, notes, status.
Для update_lead обязательно lead_id и fields. Разрешённые поля fields: full_name, due_at (YYYY-MM-DD HH:MM или null), expense, notes, status, target_action, payout (выплата клиенту, число), partner_reward (вознаграждение, число), url, platform, lead_type, source, phone, tg_username, cards. Выплату клиенту всегда называй payout, а не client_payout. Статус только из списка: В работе, Ожидание выплаты, Завершен, Отказ. Поля source (источник: Threads, Instagram, TikTok, YouTube, Telegram, Сарафанка, Реклама или свой текст), phone, tg_username, cards (через запятую: банки, где у клиента открыт счёт: Альфа-Банк, Т-Банк, ВТБ, Сбер, Озон Банк, ПСБ, Райффайзен, Газпромбанк, Открытие, Росбанк, Почта Банк) тоже можно менять. Числа передавай числами, без «₽» и пробелов.
Не выдумывай ID или цифры; если данных мало — задай вопрос, proposal=null.'''

async def ask_ai(text: str, context: str, history: str) -> dict:
    if not settings.tokenfast_api_key:
        return {"reply": "ИИ ещё не подключён. Вставьте TOKENFAST_API_KEY в .env и перезапустите бота — тогда я смогу отвечать и вести ваш трекер.", "proposal": None}
    payload = {"model": settings.tokenfast_model, "temperature": 0.25, "messages": [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": f"Данные трекера:\n{context}\n\nНедавний диалог:\n{history}\n\nНовое сообщение: {text}"}]}
    try:
        async with httpx.AsyncClient(timeout=40) as client:
            r = await client.post(f"{settings.tokenfast_base_url.rstrip('/')}/chat/completions", headers={"Authorization": f"Bearer {settings.tokenfast_api_key}"}, json=payload)
            r.raise_for_status()
        raw = r.json()["choices"][0]["message"]["content"].strip().removeprefix("```json").removesuffix("```").strip()
        return json.loads(raw)
    except (httpx.HTTPError, KeyError, ValueError, json.JSONDecodeError) as exc:
        return {"reply": f"Сейчас не смог обратиться к ИИ: {exc}. Попробуйте ещё раз.", "proposal": None}
