import asyncio, logging, html
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton as Btn, InlineKeyboardMarkup as KB, KeyboardButton, Message, ReplyKeyboardMarkup
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from . import database as db
from .ai import ask_ai
from .config import settings

router=Router(); MOSCOW=ZoneInfo(settings.timezone)
PLATFORMS=["LeadGid","RKP Group","Pampadu","FCN","Другая"]; TYPES=["РКО","МФО","Кредит","Карта","Другое"]
STATUSES=["В работе","Ожидание выплаты","Завершен","Отказ"]; DONE={"Завершен"}
class OfferForm(StatesGroup):
    platform=State(); platform_text=State(); kind=State(); kind_text=State(); name=State(); url=State(); reward=State(); payout=State(); target=State()
class LeadForm(StatesGroup):
    name=State(); due=State(); expense=State(); notes=State(); remind=State()
class EditForm(StatesGroup):
    value=State()

def allowed(uid): return settings.owner_telegram_id is None or uid==settings.owner_telegram_id
def menu(): return ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text="➕ Новый лид"),KeyboardButton(text="🎯 Офферы")],[KeyboardButton(text="📋 Лиды"),KeyboardButton(text="📊 Аналитика")],[KeyboardButton(text="🤖 Джарвис"),KeyboardButton(text="⏰ Срочно")],[KeyboardButton(text="ℹ️ Помощь")]],resize_keyboard=True)
def picker(items,prefix): return KB(inline_keyboard=[[Btn(text=x,callback_data=f"{prefix}:{i}")] for i,x in enumerate(items)])
NAV={"➕ Новый лид","🎯 Офферы","🗂 Офферы","📋 Лиды","📋 Таблица","📊 Аналитика","⏰ Срочно","ℹ️ Помощь","🧩 В работе","В работе","🪄 ИИ","✨ ИИ","🤖 Джарвис","ИИ"}
def num(x): return float(x.replace(" ","").replace("₽","").replace(",",".") or 0)
SELF_WORDS={"я"}; SKIP_WORDS={"-","нет","пропустить",""}
def is_self(text): return str(text or "").strip().lower() in SELF_WORDS
def money_value(text): return 0.0 if is_self(text) else num(str(text))
def skip_kb(callback): return KB(inline_keyboard=[[Btn(text="⏭ Пропустить",callback_data=callback)]])
LEAD_FIELD_ALIASES={"payout":"payout","client_payout":"payout","выплата":"payout","partner_reward":"partner_reward","reward":"partner_reward","вознаграждение":"partner_reward","full_name":"full_name","name":"full_name","client":"full_name","due_at":"due_at","due":"due_at","deadline":"due_at","срок":"due_at","expense":"expense","expenses":"expense","notes":"notes","note":"notes","заметка":"notes","status":"status","статус":"status","target_action":"target_action","cd":"target_action","цд":"target_action","url":"url","link":"url","platform":"platform","lead_type":"lead_type","type":"lead_type"}
NUM_LEAD_FIELDS={"payout","partner_reward","expense"}
def clean_lead_fields(fields:dict):
    clean,unknown={},[]
    for key,value in (fields or {}).items():
        field=LEAD_FIELD_ALIASES.get(str(key).strip().lower())
        if not field: unknown.append(str(key)); continue
        text="" if value is None else str(value).strip()
        if field=="payout": value=money_value(text)
        elif field in NUM_LEAD_FIELDS: value=num(text)
        elif field=="due_at":
            value=None if text.lower() in SKIP_WORDS else date(text)
            if value is None and text.lower() not in SKIP_WORDS: raise ValueError(f"срок «{text}» не распознан, нужен формат 12.12.2026 15:00")
        elif field=="status":
            if text not in STATUSES: raise ValueError(f"статус «{text}» не из списка")
            value=text
        else: value=text
        clean[field]=value
    if clean.get("full_name") and is_self(clean["full_name"]) and "payout" not in clean: clean["payout"]=0.0
    return clean,unknown
def money(x): return f"{x or 0:,.0f} ₽".replace(","," ")
def date(x):
    if x.strip() in {"","-","нет"}: return None
    for f in ("%d.%m.%Y %H:%M","%Y-%m-%d %H:%M","%d.%m %H:%M"):
        try:
            d=datetime.strptime(x.strip(),f); return d if "%Y" in f else d.replace(year=datetime.now(MOSCOW).year)
        except ValueError: pass
def offer_card(x): return f"🏦 <b>#{x.id} · {x.name}</b>\n{x.platform} · {x.lead_type}\nДоход: {money(x.partner_reward)} · клиенту: {money(x.client_payout)} · маржа: {money(x.partner_reward-x.client_payout)}\nЦД: {x.target_action or '—'}"
def lead_card(x):
    profit=(x.partner_reward or 0)-(x.payout or 0)-(x.expense or 0); due=x.due_at.strftime("%d.%m %H:%M") if x.due_at else "—"
    return f"🏦 <b>#{x.id} · {x.offer}</b>\n{x.platform} · {x.lead_type} · <b>{x.status}</b>\nКлиент: {x.full_name or '—'}\nЦД: {x.target_action or '—'}\nВознаграждение: {money(x.partner_reward)} · выплата клиенту: {money(x.payout)} · расход: {money(x.expense)}\n<b>Потенциальная прибыль: {money(profit)}</b> · срок: {due}" + (f"\n🔗 {x.url}" if x.url else "")
def cell(value,width):
    value=html.escape(str(value or "—")).replace("\n"," ")
    return (value[:width-1]+"…") if len(value)>width else value.ljust(width)
async def send_lead_table(m:Message,status=None):
    xs=await db.list_leads(m.from_user.id,status=status,limit=30)
    title="ЛИДЫ В РАБОТЕ" if status=="В работе" else "ВСЕ ЛИДЫ"
    if not xs:
        await m.answer(f"<b>📋 {title}</b>\n\nЗаписей пока нет."); return
    rows=[f"{'ID':<4}{'Оффер':<13}{'Клиент':<11}{'Срок':<8}{'Прибыль':>10}",
          "─"*46]
    income=cost=0
    for x in xs:
        profit=(x.partner_reward or 0)-(x.payout or 0)-(x.expense or 0)
        income+=x.partner_reward or 0; cost+=(x.payout or 0)+(x.expense or 0)
        due=x.due_at.strftime("%d.%m") if x.due_at else "—"
        profit_text=f"+{money(profit)}" if profit>=0 else money(profit)
        rows.append(f"#{x.id:<3}{cell(x.offer,13)}{cell(x.full_name,11)}{due:<8}{profit_text:>10}")
    table="\n".join(rows)
    summary=f"<b>📋 {title}</b>\n<pre>{table}</pre>\n💰 Доход: <b>{money(income)}</b> · Расходы: <b>{money(cost)}</b>\n<b>Ожидаемая прибыль: {money(income-cost)}</b>"
    if len(xs)==30: summary+="\nПоказаны первые 30 записей."
    buttons=[[Btn(text=f"Открыть лид #{x.id}",callback_data=f"lead:view:{x.id}")] for x in xs[:10]]
    await m.answer(summary,reply_markup=KB(inline_keyboard=buttons) if buttons else None)
async def guard(e):
    if allowed(e.from_user.id): return True
    if isinstance(e,Message): await e.answer("Доступ только для владельца бота.")
    else: await e.answer("Нет доступа",show_alert=True)
    return False
async def delete_message(chat_id,message_id):
    try: await bot.delete_message(chat_id,message_id)
    except Exception: pass
async def set_prompt(state:FSMContext,message_id:int): await state.update_data(prompt_message_id=message_id)
async def clear_prompt(chat_id:int,state:FSMContext):
    old=(await state.get_data()).get("prompt_message_id")
    if old: await delete_message(chat_id,old)
async def prompt(message:Message,state:FSMContext,text:str,markup=None):
    await clear_prompt(message.chat.id,state)
    sent=await message.answer(text,reply_markup=markup)
    await set_prompt(state,sent.message_id)
    return sent
def offer_actions(x):
    return KB(inline_keyboard=[
        [Btn(text="✏️ Название",callback_data=f"oe:{x.id}:name"),Btn(text="✏️ Площадка",callback_data=f"oe:{x.id}:platform")],
        [Btn(text="✏️ Тип",callback_data=f"oe:{x.id}:lead_type"),Btn(text="✏️ Ссылка",callback_data=f"oe:{x.id}:referral_url")],
        [Btn(text="✏️ Вознаграждение",callback_data=f"oe:{x.id}:partner_reward"),Btn(text="✏️ Выплата",callback_data=f"oe:{x.id}:client_payout")],
        [Btn(text="✏️ ЦД",callback_data=f"oe:{x.id}:target_action")],
        [Btn(text="🗑 Удалить оффер",callback_data=f"od:{x.id}")]])
def lead_actions(x):
    return KB(inline_keyboard=[
        [Btn(text="✏️ ФИО",callback_data=f"le:{x.id}:full_name"),Btn(text="✏️ Срок",callback_data=f"le:{x.id}:due_at")],
        [Btn(text="✏️ Расход",callback_data=f"le:{x.id}:expense"),Btn(text="✏️ Заметка",callback_data=f"le:{x.id}:notes")],
        [Btn(text="✏️ Выплата",callback_data=f"le:{x.id}:payout"),Btn(text="✏️ Вознаграждение",callback_data=f"le:{x.id}:partner_reward")],
        [Btn(text="✏️ ЦД",callback_data=f"le:{x.id}:target_action")],
        [Btn(text="Изменить статус",callback_data=f"ls:{x.id}")]])

@router.message(Command("backup"))
async def cmd_backup(m:Message):
    if not settings.owner_telegram_id or m.from_user.id != settings.owner_telegram_id or m.chat.type != "private":
        return
    try:
        await m.answer("Создаю резервную копию базы…")
        await send_backup()
    except Exception:
        logging.exception("Backup command failed")
        await m.answer("Не удалось отправить резервную копию. Проверьте настройки сервера.")


@router.message(Command("rko_import"))
async def rko_import_preview(m: Message):
    if not m.from_user or m.from_user.id != settings.owner_telegram_id or m.chat.type != "private":
        return
    from .rko_group import offer_detail, CatalogError
    from uuid import UUID
    try:
        ident = str(UUID((m.text or "").partition(" ")[2].strip()))
        data = await offer_detail(ident)
        if not isinstance(data, dict) or data.get("uuid") != ident or data.get("state") != "open":
            await m.answer("Оффер недоступен для импорта."); return
        await m.answer("<b>"+html.escape(str(data.get("title") or "")[:160])+"</b>\nСохранить неактивный черновик? Выплаты и ссылки необходимо проверить отдельно.",
            reply_markup=KB(inline_keyboard=[[Btn(text="Импортировать черновик", callback_data="rkoimp:"+ident), Btn(text="Отмена", callback_data="rkocancel")]]))
    except (ValueError, CatalogError):
        await m.answer("Не удалось получить оффер. Используйте /rko_import UUID.")

@router.callback_query(F.data.startswith("rkoimp:"))
async def rko_import_confirm(c: CallbackQuery):
    if c.from_user.id != settings.owner_telegram_id or not isinstance(c.message, Message) or c.message.chat.type != "private":
        await c.answer("Нет доступа"); return
    await c.answer()
    from .rko_group import import_draft
    try:
        ident, created = await import_draft(c.from_user.id, c.data.split(":",1)[1])
        await c.message.edit_text(("Черновик сохранён" if created else "Оффер уже импортирован")+" — CRM №"+str(ident))
    except Exception:
        await c.message.answer("Не удалось завершить импорт. Проверьте карточку и повторите.")

@router.callback_query(F.data == "rkocancel")
async def rko_import_cancel(c: CallbackQuery):
    if c.from_user.id != settings.owner_telegram_id or not isinstance(c.message, Message) or c.message.chat.type != "private":
        await c.answer("Нет доступа"); return
    await c.answer()
    await c.message.edit_text("Импорт отменён.")

@router.message(CommandStart())
async def start(m:Message):
    if await guard(m): await m.answer("<b>RKO Lead Manager</b>\nСначала добавьте оффер, затем лиды будут создаваться из него в два клика.",reply_markup=menu())
@router.message(StateFilter(OfferForm), F.text.in_(NAV))
@router.message(StateFilter(LeadForm), F.text.in_(NAV))
@router.message(StateFilter(EditForm), F.text.in_(NAV))
async def block_navigation(m:Message,state:FSMContext):
    await m.answer("Сначала закончите текущий шаг или отмените его — меню не переключает режим во время заполнения.",reply_markup=KB(inline_keyboard=[[Btn(text="✖ Отменить заполнение",callback_data="flow:cancel")]]))
@router.callback_query(F.data=="flow:cancel")
async def cancel_flow(c:CallbackQuery,state:FSMContext):
    await clear_prompt(c.message.chat.id,state); await state.clear(); await c.message.edit_text("Заполнение отменено."); await c.answer()
@router.message(F.text=="ℹ️ Помощь")
async def help_(m:Message): await m.answer("<b>Логика:</b>\n1. В «🎯 Офферы» один раз укажите площадку, тип, ссылку, ЦД и экономику.\n2. В «➕ Новый лид» выберите оффер — бот сам подставит ссылку, ЦД, вознаграждение и выплату.\n3. Введите только ФИО, срок, расход и заметку.\n\nВознаграждение — ваш доход от партнёрки. Выплата клиенту — ваши траты на него.")

@router.message(F.text.in_({"🎯 Офферы", "🗂 Офферы"}))
async def offers(m:Message):
    if not await guard(m): return
    items=await db.list_offers(m.from_user.id); rows=[[Btn(text="➕ Создать оффер",callback_data="offer:new")]]+[[Btn(text=f"{x.platform} · {x.name}",callback_data=f"offer:view:{x.id}")] for x in items]
    await m.answer("<b>Справочник офферов</b>\nДанные из него автоматически подставятся в каждый лид.",reply_markup=KB(inline_keyboard=rows))
@router.callback_query(F.data=="offer:new")
async def offer_new(c:CallbackQuery,state:FSMContext):
    await c.message.delete(); await state.set_state(OfferForm.platform); await prompt(c.message,state,"Выберите площадку:",picker(PLATFORMS,"platform")); await c.answer()
@router.callback_query(OfferForm.platform,F.data.startswith("platform:"))
async def offer_platform(c:CallbackQuery,state:FSMContext):
    value=PLATFORMS[int(c.data.split(":")[1])]; await c.message.delete()
    if value=="Другая":
        await state.set_state(OfferForm.platform_text); await prompt(c.message,state,"Напишите название площадки, например «ЛК Регбиз Альфы»:"); await c.answer(); return
    await state.update_data(platform=value); await state.set_state(OfferForm.kind); await prompt(c.message,state,"Выберите тип:",picker(TYPES,"kind")); await c.answer()
@router.message(OfferForm.platform_text)
async def offer_platform_text(m:Message,state:FSMContext):
    await state.update_data(platform=m.text.strip()); await state.set_state(OfferForm.kind); await prompt(m,state,"Выберите тип:",picker(TYPES,"kind"))
@router.callback_query(OfferForm.kind,F.data.startswith("kind:"))
async def offer_kind(c:CallbackQuery,state:FSMContext):
    value=TYPES[int(c.data.split(":")[1])]; await c.message.delete()
    if value=="Другое":
        await state.set_state(OfferForm.kind_text); await prompt(c.message,state,"Напишите тип, например «ЛК», «Регбиз» или другой:"); await c.answer(); return
    await state.update_data(kind=value); await state.set_state(OfferForm.name); await prompt(c.message,state,"Название оффера / банка, например «РКО Альфа-Банк»:"); await c.answer()
@router.message(OfferForm.kind_text)
async def offer_kind_text(m:Message,state:FSMContext):
    await state.update_data(kind=m.text.strip()); await state.set_state(OfferForm.name); await prompt(m,state,"Название оффера / банка, например «РКО Альфа-Банк»:")
@router.message(OfferForm.name)
async def of_name(m:Message,state:FSMContext): await state.update_data(name=m.text.strip()); await state.set_state(OfferForm.url); await prompt(m,state,"Реферальная ссылка (сохранится и будет подставляться автоматически):")
@router.message(OfferForm.url)
async def of_url(m:Message,state:FSMContext): await state.update_data(url=m.text.strip()); await state.set_state(OfferForm.reward); await prompt(m,state,"Вознаграждение от партнёрки за выполненный лид, ₽:")
@router.message(OfferForm.reward)
async def of_reward(m:Message,state:FSMContext):
    try: x=num(m.text)
    except ValueError: await m.answer("Введите число, например 5000"); return
    await state.update_data(reward=x); await state.set_state(OfferForm.payout); await prompt(m,state,"Сколько вы платите клиенту за этот оффер, ₽ (или 0; «Я» — если оффер делаете сами):")
@router.message(OfferForm.payout)
async def of_payout(m:Message,state:FSMContext):
    try: x=money_value(m.text)
    except ValueError: await m.answer("Введите число, например 1500"); return
    await state.update_data(payout=x); await state.set_state(OfferForm.target); await prompt(m,state,"Целевое действие: что должен сделать клиент?")
@router.message(OfferForm.target)
async def of_done(m:Message,state:FSMContext):
    d=await state.get_data(); await clear_prompt(m.chat.id,state); await state.clear()
    x=await db.add_offer(m.from_user.id,platform=d["platform"],lead_type=d["kind"],name=d["name"],referral_url=d["url"],partner_reward=d["reward"],client_payout=d["payout"],target_action=m.text.strip())
    await m.answer("✅ Оффер сохранён.\n\n"+offer_card(x),reply_markup=menu())
@router.callback_query(F.data.startswith("offer:view:"))
async def of_view(c:CallbackQuery):
    x=await db.get_offer(c.from_user.id,int(c.data.rsplit(":",1)[1]))
    if x: await c.message.answer(offer_card(x),reply_markup=offer_actions(x))
    await c.answer()
@router.callback_query(F.data.startswith("oe:"))
async def offer_edit(c:CallbackQuery,state:FSMContext):
    _,oid,field=c.data.split(":")
    labels={"name":"название","platform":"площадку","lead_type":"тип","referral_url":"реферальную ссылку","partner_reward":"вознаграждение (только число)","client_payout":"выплату клиенту (только число)","target_action":"ЦД"}
    await state.update_data(edit_entity="offer",edit_id=int(oid),edit_field=field,edit_card=c.message.message_id)
    await state.set_state(EditForm.value); await c.message.edit_text(f"Введите новое значение: {labels[field]}."); await c.answer()
@router.callback_query(F.data.startswith("od:"))
async def offer_delete_request(c:CallbackQuery):
    oid=c.data.split(":")[1]
    await c.message.edit_text("Удалить оффер? Лиды, которые уже были созданы из него, сохранятся как история.",reply_markup=KB(inline_keyboard=[[Btn(text="🗑 Да, удалить",callback_data=f"odconfirm:{oid}"),Btn(text="Отмена",callback_data="odcancel")]])); await c.answer()
@router.callback_query(F.data=="odcancel")
async def offer_delete_cancel(c:CallbackQuery):
    await c.message.edit_text("Удаление отменено."); await c.answer()
@router.callback_query(F.data.startswith("odconfirm:"))
async def offer_delete_confirm(c:CallbackQuery):
    ok=await db.delete_offer(c.from_user.id,int(c.data.split(":")[1]))
    await c.message.edit_text("✅ Оффер удалён." if ok else "Оффер уже не найден."); await c.answer()

@router.message(F.text=="➕ Новый лид")
async def new_lead(m:Message):
    if not await guard(m): return
    xs=await db.list_offers(m.from_user.id)
    if not xs:
        await m.answer("Сначала создайте хотя бы один оффер. Нажмите кнопку ниже — она откроет создание сразу.",reply_markup=KB(inline_keyboard=[[Btn(text="➕ Создать оффер",callback_data="offer:new")]])); return
    await m.answer("Выберите оффер. Все постоянные данные подставятся сами:",reply_markup=KB(inline_keyboard=[[Btn(text=f"🏦 {x.platform} · {x.name}",callback_data=f"lead:offer:{x.id}")] for x in xs]))
@router.callback_query(F.data.startswith("lead:offer:"))
async def lead_offer(c:CallbackQuery,state:FSMContext):
    x=await db.get_offer(c.from_user.id,int(c.data.rsplit(":",1)[1]))
    if not x: await c.answer("Оффер не найден",show_alert=True); return
    await c.message.delete(); await state.update_data(offer_id=x.id); await state.set_state(LeadForm.name); await prompt(c.message,state,offer_card(x)+"\n\nВведите ФИО клиента:"); await c.answer()
@router.message(LeadForm.name)
async def ld_name(m:Message,state:FSMContext): await state.update_data(name=(m.text or "").strip()); await state.set_state(LeadForm.due); await prompt(m,state,"Срок / дата следующего действия (ЦД): ДД.ММ.ГГГГ ЧЧ:ММ. Можно пропустить.",skip_kb("lf:skip:due"))
@router.message(LeadForm.due)
async def ld_due(m:Message,state:FSMContext):
    raw=(m.text or "").strip(); due=None
    if raw.lower() not in SKIP_WORDS:
        due=date(raw)
        if not due: await m.answer("Формат: 12.12.2026 15:00 или нажмите «⏭ Пропустить»"); return
    await state.update_data(due=due); await state.set_state(LeadForm.expense); await prompt(m,state,"Дополнительные расходы на клиента, ₽ (или 0):")
@router.callback_query(LeadForm.due,F.data=="lf:skip:due")
async def ld_due_skip(c:CallbackQuery,state:FSMContext):
    await state.update_data(due=None); await state.set_state(LeadForm.expense); await c.message.delete(); await prompt(c.message,state,"Дополнительные расходы на клиента, ₽ (или 0):"); await c.answer()
@router.message(LeadForm.expense)
async def ld_expense(m:Message,state:FSMContext):
    try: x=num(m.text)
    except ValueError: await m.answer("Введите число, например 0 или 300"); return
    await state.update_data(expense=x); await state.set_state(LeadForm.notes); await prompt(m,state,"Заметка (или -):")
@router.message(LeadForm.notes)
async def ld_notes(m:Message,state:FSMContext): await state.update_data(notes="" if m.text.strip()=="-" else m.text.strip()); await state.set_state(LeadForm.remind); await prompt(m,state,"Когда напомнить? ДД.ММ.ГГГГ ЧЧ:ММ или пропустите.",skip_kb("lf:skip:remind"))
@router.message(LeadForm.remind)
async def ld_done(m:Message,state:FSMContext):
    raw=(m.text or "").strip(); when=None
    if raw.lower() not in SKIP_WORDS:
        when=date(raw)
        if not when: await m.answer("Лид не сохранён. Введите дату формата 12.12.2026 15:00 или нажмите «⏭ Пропустить»"); return
    await finish_new_lead(m,state,m.from_user.id,await state.get_data(),when)
@router.callback_query(LeadForm.remind,F.data=="lf:skip:remind")
async def ld_remind_skip(c:CallbackQuery,state:FSMContext):
    await c.answer(); await finish_new_lead(c.message,state,c.from_user.id,await state.get_data(),None)
async def finish_new_lead(message:Message,state:FSMContext,uid:int,d:dict,when):
    await clear_prompt(message.chat.id,state); await state.clear()
    o=await db.get_offer(uid,d["offer_id"])
    if not o: await message.answer("Оффер не найден, лид не сохранён.",reply_markup=menu()); return
    x=await db.add_lead(uid,offer_id=o.id,platform=o.platform,lead_type=o.lead_type,offer=o.name,url=o.referral_url,full_name=d["name"],payout=0.0 if is_self(d["name"]) else o.client_payout,partner_reward=o.partner_reward,expense=d["expense"],target_action=o.target_action,status="В работе",due_at=d["due"],notes=d["notes"])
    if when: await create_reminder(x,uid,when,f"Проверьте лид #{x.id}: {x.offer} · {x.full_name}")
    await message.answer("✅ Лид сохранён.\n\n"+lead_card(x),reply_markup=menu())

@router.message(F.text.in_({"📋 Лиды", "📋 Таблица", "📋 создать таблицу"}))
async def leads(m:Message):
    await send_lead_table(m)
@router.callback_query(F.data.startswith("lead:view:"))
async def lead_view(c:CallbackQuery):
    x=await db.get_lead(c.from_user.id,int(c.data.rsplit(":",1)[1]))
    if not x: await c.answer("Не найден",show_alert=True); return
    await c.message.answer(lead_card(x),reply_markup=lead_actions(x)); await c.answer()
@router.callback_query(F.data.startswith("ls:"))
async def lead_status_menu(c:CallbackQuery):
    lid=c.data.split(":")[1]
    await c.message.edit_text("Выберите новый статус:",reply_markup=picker(STATUSES,f"status:{lid}")); await c.answer()
@router.callback_query(F.data.startswith("status:"))
async def status(c:CallbackQuery):
    _,lid,idx=c.data.split(":"); x=await db.update_lead(c.from_user.id,int(lid),status=STATUSES[int(idx)])
    await c.message.edit_text("✅ Статус обновлён\n\n"+lead_card(x),reply_markup=lead_actions(x)); await c.answer()
@router.callback_query(F.data.startswith("le:"))
async def lead_edit(c:CallbackQuery,state:FSMContext):
    _,lid,field=c.data.split(":")
    labels={"full_name":"ФИО","due_at":"срок в формате 12.12.2026 15:00 или -","expense":"расход (только число)","notes":"заметку","payout":"выплату клиенту (только число)","partner_reward":"вознаграждение (только число)","target_action":"ЦД"}
    await state.update_data(edit_entity="lead",edit_id=int(lid),edit_field=field,edit_card=c.message.message_id)
    await state.set_state(EditForm.value); await c.message.edit_text(f"Введите новое значение: {labels[field]}."); await c.answer()
@router.message(EditForm.value)
async def edit_value(m:Message,state:FSMContext):
    data=await state.get_data(); entity=data.get("edit_entity"); field=data.get("edit_field"); ident=data.get("edit_id")
    value=m.text.strip()
    try:
        if field in {"client_payout","payout"}: value=money_value(value)
        elif field in {"partner_reward","expense"}: value=num(value)
        elif field=="due_at":
            value=date(value)
            if m.text.strip() not in {"","-"} and not value: raise ValueError("дата должна быть в формате 12.12.2026 15:00")
        if entity=="offer": item=await db.update_offer(m.from_user.id,ident,**{field:value}); text=offer_card(item); markup=offer_actions(item)
        else: item=await db.update_lead(m.from_user.id,ident,**{field:value}); text=lead_card(item); markup=lead_actions(item)
        if not item: raise ValueError("запись не найдена")
    except (TypeError,ValueError) as exc:
        await m.answer(f"Не изменил: {exc}. Повторите ввод."); return
    await state.clear()
    await delete_message(m.chat.id,m.message_id)
    try: await bot.edit_message_text(text,m.chat.id,data["edit_card"],reply_markup=markup)
    except Exception: await m.answer("✅ Изменено.\n\n"+text,reply_markup=markup)

# Compatibility with the first keyboard. Telegram keeps a reply keyboard until /start
# is sent again, so old labels must remain actionable after an update.
@router.message(F.text.in_({"🧩 В работе", "В работе"}))
async def active_leads(m:Message):
    await send_lead_table(m,status="В работе")

async def ai_context(uid:int) -> str:
    offers=await db.list_offers(uid)
    leads=await db.list_leads(uid,limit=80)
    offer_text="\n".join(f"Оффер #{x.id}: {x.platform}; {x.lead_type}; {x.name}; доход={x.partner_reward}; клиенту={x.client_payout}; ЦД={x.target_action}" for x in offers) or "Офферов нет."
    lead_text="\n".join(f"Лид #{x.id}: оффер={x.offer}; клиент={x.full_name}; статус={x.status}; срок={x.due_at}; доход={x.partner_reward}; выплата={x.payout}; расход={x.expense}" for x in leads) or "Лидов нет."
    return f"ОФФЕРЫ:\n{offer_text}\n\nЛИДЫ:\n{lead_text}"

@router.message(F.text.in_({"🪄 ИИ", "✨ ИИ", "🤖 Джарвис", "ИИ"}))
async def jarvis_intro(m:Message):
    await m.answer("Я на связи. Напишите обычным сообщением: вопрос по работе, просьбу напомнить о задаче, добавить лид или оценить оффер. Я буду помнить контекст диалога и предложу изменения в базе для подтверждения.",reply_markup=menu())

@router.message(Command("rko"))
async def rko_search(m:Message):
    if not settings.owner_telegram_id or m.from_user.id != settings.owner_telegram_id or m.chat.type != "private": return
    import os
    from aiohttp import ClientSession, ClientTimeout
    q=(m.text or "").partition(" ")[2].strip().casefold()
    if not q:
        await m.answer("Введите /rko название банка или UUID"); return
    key=os.environ.get("RKO_GROUP_API_KEY","").strip()
    if not key:
        await m.answer("Ключ RKO не настроен"); return
    await m.answer("Ищу в каталоге RKO Group…")
    seen=set(); matches=[]; complete=False
    try:
        async with ClientSession(timeout=ClientTimeout(total=15)) as session:
            for page in range(1,31):
                async with session.post("https://rko-group.ru/api/app/v1/offer/list",headers={"X-API-Key":key,"Accept":"application/json"},json={"pagination":{"page":page,"per_page":100}},allow_redirects=False) as response:
                    if response.status != 200: raise ValueError("HTTP "+str(response.status))
                    body=await response.json(content_type=None)
                if body.get("error"): raise ValueError("API error")
                data=body["data"]; pagination=data["pagination"]
                if pagination.get("page") != page: raise ValueError(f"pagination: requested {page}, received {pagination.get('page')}")
                for item in data["items"]:
                    ident=str(item.get("uuid") or "")
                    if not ident or ident in seen: continue
                    seen.add(ident)
                    title=str(item.get("title") or "")
                    if q in title.casefold() or q==ident.casefold(): matches.append((title,ident,str(item.get("state") or "")))
                if page>=pagination["pages"]:
                    complete=True; break
    except Exception as exc:
        await m.answer("Поиск неполный: "+html.escape(str(exc) if isinstance(exc, ValueError) and str(exc).startswith(("pagination:", "HTTP ", "API error")) else type(exc).__name__))
    lines=[f"<b>{html.escape(t[:160])}</b> · {html.escape(st[:40])}\n<code>{html.escape(i[:80])}</code>" for t,i,st in matches[:12]]
    await m.answer(f"Найдено: {len(matches)}; проверено: {len(seen)}"+("" if complete else " (неполный каталог)")+"\n\n"+("\n\n".join(lines) or "Совпадений нет.")+("\nУточните запрос для остальных результатов." if len(matches)>12 else ""))

@router.message(Command("rko_offer"))
async def rko_offer(m:Message):
    if not settings.owner_telegram_id or not m.from_user or m.from_user.id != settings.owner_telegram_id or m.chat.type != "private": return
    import os
    from uuid import UUID
    from aiohttp import ClientSession, ClientTimeout
    from html import escape
    try:
        ident=str(UUID((m.text or "").partition(" ")[2].strip()))
    except ValueError:
        await m.answer("Используйте /rko_offer UUID"); return
    key=os.environ.get("RKO_GROUP_API_KEY","").strip()
    if not key:
        await m.answer("Ключ RKO не настроен"); return
    try:
        async with ClientSession(timeout=ClientTimeout(total=20)) as session:
            async with session.get("https://rko-group.ru/api/app/v1/offer/"+ident,headers={"X-API-Key":key,"Accept":"application/json"},allow_redirects=False) as response:
                if response.status != 200:
                    await m.answer(f"RKO API: HTTP {response.status}"); return
                body=await response.json(content_type=None)
        data=body.get("data")
        if body.get("error") or not isinstance(data,dict):
            await m.answer("API не вернул карточку"); return
        import re
        def clean(value,limit):
            return escape(re.sub(r"<[^>]*>", " ", str(value or ""))[:limit])
        rate=data.get("user_rate") or {}
        price=rate.get("display_price") or {}
        def rub(value):
            from decimal import Decimal
            try:
                return format(Decimal(str(value)), ",.2f").replace(",", " ").replace(".00", "").replace(".", ",")
            except Exception:
                return str(value or "")
        states={"open":"Активен","closed":"Закрыт","paused":"Приостановлен","draft":"Черновик","archived":"Архив"}
        lines=["<b>"+clean(data.get("title"),200)+"</b>", "Статус: "+clean(states.get(data.get("state"),data.get("state")),50), "UUID: <code>"+ident+"</code>", "", "<b>Вознаграждение партнёра</b>"]
        if price.get("value") is not None:
            lines.append("Ставка партнёра: "+clean(" ".join(x for x in ({"to":"до","from":"от"}.get(price.get("sign"),""),rub(price.get("value")),{"rub":"₽","percent":"%"}.get(price.get("unit"),str(price.get("unit") or ""))) if x),100))
        for action in (rate.get("actions") or [])[:5]:
            if isinstance(action,dict):
                target=action.get("target_action") or {}
                lines.append("Цель: "+clean(target.get("title"),150)+" — "+clean(rub(action.get("reward")),40)+" "+clean({"fixed":"₽","percent":"%"}.get(action.get("reward_type"),action.get("reward_type")),30))
        await m.answer("\n".join(lines))
        description=data.get("description") or data.get("short_description")
        if description:
            await m.answer("<b>Полные условия партнёрки (внутренние)</b>\n"+clean(description,2500))
        else:
            await m.answer("Описание отсутствует")
    except Exception as exc:
        await m.answer("Ошибка карточки: "+escape(type(exc).__name__))

@router.message(Command("channel_links"))
async def cmd_channel_links(m:Message):
    if not settings.owner_telegram_id or m.from_user.id!=settings.owner_telegram_id or m.chat.type!="private":
        return
    from . import channel_attribution as channel
    if not settings.client_bot_token or settings.client_bot_token==settings.bot_token:
        await m.answer("Клиентский бот не настроен.")
        return
    try:
        async with Bot(settings.client_bot_token) as client:
            identity=await client.get_me()
            if (identity.username or "").lower()!="clientrkobot":
                raise ValueError("Настроен другой клиентский бот")
            links=await channel.ensure_links(client,settings.owner_telegram_id)
        lines=["Приглашения в @bank1r · заявки принимаете вручную."]
        for source,row in links.items():
            lines.append(channel.LABELS[source]+": "+row["invite_link"])
            if settings.webapp_base.startswith("https://"):
                lines.append("С учётом переходов: "+settings.webapp_base+"/go/channel/"+source)
        await m.answer("\n\n".join(lines),parse_mode=None,disable_web_page_preview=True)
    except ValueError as exc:
        await m.answer(str(exc),parse_mode=None)
    except Exception as exc:
        logging.warning("Channel link creation unavailable: %s",type(exc).__name__)
        await m.answer("Не удалось создать ссылки. Проверьте права @clientrkobot в канале и повторите /channel_links.")


@router.message(Command("channel_stats"))
async def cmd_channel_stats(m:Message):
    if not settings.owner_telegram_id or m.from_user.id!=settings.owner_telegram_id or m.chat.type!="private":
        return
    from .channel_attribution import report
    rows=await report(settings.owner_telegram_id)
    lines=["@bank1r · статистика с начала учёта","Переходы по отслеживаемой ссылке / уникальные заявители / вступившие"]
    for row in rows:
        lines.append(f"{row['label']}: {row['clicks']} / {row['requests']} / {row['joined']}")
    lines.append("Прямые Telegram-ссылки не учитывают переходы. Вступления — после наблюдаемой заявки; повторные заявки одного пользователя не суммируются.")
    await m.answer("\n".join(lines),parse_mode=None)


@router.message(Command("rko_check"))
async def rko_check(m:Message):
    if not settings.owner_telegram_id or m.from_user.id != settings.owner_telegram_id or m.chat.type != "private": return
    import os
    from aiohttp import ClientSession, ClientTimeout
    key=os.environ.get("RKO_GROUP_API_KEY","").strip()
    if not key:
        await m.answer("RKO API: ключ не настроен"); return
    try:
        async with ClientSession(timeout=ClientTimeout(total=20)) as session:
            async with session.post("https://rko-group.ru/api/app/v1/offer/list",headers={"X-API-Key":key,"Accept":"application/json"},json={},allow_redirects=False) as response:
                status=response.status
                try:
                    body=await response.json(content_type=None)
                    shape=type(body).__name__
                    if isinstance(body,dict):
                        shape += "; поля: " + ", ".join(str(k)[:40] for k in list(body)[:20])
                        data=body.get("data")
                        if isinstance(data,list): shape += f"; записей: {len(data)}"
                        elif isinstance(data,dict):
                            shape += "; data: " + ", ".join(str(k)[:40] for k in list(data)[:20])
                            items=data.get("items")
                            if isinstance(items,list):
                                shape += f"; items: {len(items)}"
                                if items and isinstance(items[0],dict):
                                    shape += "; item fields: " + ", ".join(str(k)[:60]+":"+type(v).__name__ for k,v in list(items[0].items())[:60])
                            pagination=data.get("pagination")
                            if isinstance(pagination,dict):
                                shape += "; pagination: " + ", ".join(str(k)+":"+str(v) for k,v in pagination.items() if isinstance(v,(int,bool)))
                        shape += "; API error: " + ("yes" if body.get("error") else "no")
                    elif isinstance(body,list): shape += f"; записей: {len(body)}"
                except Exception:
                    shape="не JSON"
                result=f"RKO API: HTTP {status}; {shape}"
                logging.info("RKO diagnostic HTTP %s",status)
                await m.answer(html.escape(result))
    except Exception as exc:
        await m.answer("RKO API: ошибка соединения ("+type(exc).__name__+")")

@router.message(StateFilter(None), F.text, ~F.text.in_({"➕ Новый лид","🎯 Офферы","🗂 Офферы","📋 Лиды","📋 Таблица","📋 создать таблицу","📊 Аналитика","⏰ Срочно","ℹ️ Помощь","🧩 В работе","В работе","🪄 ИИ","✨ ИИ","🤖 Джарвис","ИИ"}))
async def jarvis_chat(m:Message,state:FSMContext):
    # This final handler catches every ordinary message that is not part of a form or menu.
    if not await guard(m): return
    text=m.text.strip()
    if not text or text.startswith("/"): return
    # A table is accounting output, not a task for the language model: render it
    # directly so it is always narrow, readable and numerically consistent.
    if "таблиц" in text.lower() or "таблица" in text.lower():
        active="в работе" in text.lower() or "активн" in text.lower()
        await send_lead_table(m,status="В работе" if active else None)
        return
    history=await db.recent_chat(m.from_user.id)
    history_text="\n".join(f"{x.role}: {x.content}" for x in history)
    await db.add_chat_message(m.from_user.id,"user",text)
    result=await ask_ai(text,await ai_context(m.from_user.id),history_text)
    reply=str(result.get("reply") or "Не понял запрос. Сформулируйте чуть подробнее.")
    await db.add_chat_message(m.from_user.id,"assistant",reply)
    proposal=result.get("proposal")
    if not proposal or proposal.get("kind") in {None,"none"}:
        await m.answer(reply); return
    await state.update_data(ai_proposal=proposal)
    fields=proposal.get("fields") or {}
    preview="\n".join(f"• {k}: {v}" for k,v in fields.items() if v not in (None,""))
    if proposal.get("offer_id"): preview=f"• оффер #{proposal['offer_id']}\n"+preview
    if proposal.get("lead_id") and proposal.get("kind")=="update_lead": preview=f"• лид #{proposal['lead_id']}\n"+preview
    kb=KB(inline_keyboard=[[Btn(text="✅ Применить",callback_data="jarvis:apply"),Btn(text="✖ Отмена",callback_data="jarvis:cancel")]])
    await m.answer(f"{reply}\n\n<b>Предлагаю изменить:</b>\n{preview or 'уточните данные'}",reply_markup=kb)

@router.callback_query(F.data.startswith("jarvis:"))
async def jarvis_apply(c:CallbackQuery,state:FSMContext):
    if c.data=="jarvis:cancel":
        await state.update_data(ai_proposal=None); await c.message.edit_text("Изменение отменено."); await c.answer(); return
    proposal=(await state.get_data()).get("ai_proposal")
    if not proposal: await c.answer("Предложение устарело",show_alert=True); return
    kind=proposal.get("kind"); fields=proposal.get("fields") or {}; uid=c.from_user.id; item=None
    try:
        if kind=="create_offer":
            required={"platform","lead_type","name"}
            if not required.issubset(fields): raise ValueError("не хватает названия, площадки или типа")
            item=await db.add_offer(uid,platform=str(fields["platform"]),lead_type=str(fields["lead_type"]),name=str(fields["name"]),referral_url=str(fields.get("referral_url","")),partner_reward=float(fields.get("partner_reward",0)),client_payout=float(fields.get("client_payout",0)),target_action=str(fields.get("target_action","")))
            result="✅ Оффер создан.\n\n"+offer_card(item)
        elif kind=="create_lead":
            offer=await db.get_offer(uid,int(proposal.get("offer_id")))
            if not offer: raise ValueError("не найден указанный оффер")
            due=date(str(fields.get("due_at") or ""))
            full_name=str(fields.get("full_name") or "")
            item=await db.add_lead(uid,offer_id=offer.id,platform=offer.platform,lead_type=offer.lead_type,offer=offer.name,url=offer.referral_url,full_name=full_name,payout=0.0 if is_self(full_name) else offer.client_payout,partner_reward=offer.partner_reward,expense=num(str(fields.get("expense") or 0)),target_action=offer.target_action,status=fields.get("status") if fields.get("status") in STATUSES else "В работе",due_at=due,notes=str(fields.get("notes") or ""))
            result="✅ Лид создан.\n\n"+lead_card(item)
        elif kind=="update_lead":
            if not proposal.get("lead_id"): raise ValueError("не указан номер лида")
            clean,unknown=clean_lead_fields(fields)
            if not clean: raise ValueError("не нашёл полей для изменения"+(": "+", ".join(unknown) if unknown else ""))
            item=await db.update_lead(uid,int(proposal["lead_id"]),**clean)
            if not item: raise ValueError("лид не найден")
            note="\n\n⚠️ Не применил неизвестные поля: "+", ".join(unknown) if unknown else ""
            result=f"✅ Лид #{item.id} обновлён.\n\n"+lead_card(item)+note
        else: raise ValueError("непонятное действие")
    except (ValueError,TypeError) as exc:
        await c.message.edit_text(f"Не применил изменение: {exc}."); await c.answer(); return
    await state.update_data(ai_proposal=None); await db.add_chat_message(uid,"assistant",result); await c.message.edit_text(result); await c.answer()

@router.message(F.text=="📊 Аналитика")
async def analytics(m:Message):
    xs=await db.list_leads(m.from_user.id,limit=1000); now=datetime.now()
    def stat(a):
        r=sum(x.partner_reward or 0 for x in a); c=sum((x.payout or 0)+(x.expense or 0) for x in a); return len(a),r,c,r-c
    week=stat([x for x in xs if x.created_at>=now-timedelta(days=7)]); month=[x for x in xs if x.created_at.year==now.year and x.created_at.month==now.month]; mo=stat(month); done=stat([x for x in month if x.status in DONE]); ranks={}
    for x in xs: ranks.setdefault(x.offer,[0,0,0]); ranks[x.offer][0]+=1; ranks[x.offer][1]+=x.partner_reward or 0; ranks[x.offer][2]+=x.status in DONE
    top="\n".join(f"• {n}: {v[0]} лидов, выполнено {v[2]}, потенциально {money(v[1])}" for n,v in sorted(ranks.items(),key=lambda z:(z[1][2],z[1][0]),reverse=True)[:5]) or "—"
    await m.answer(f"<b>📊 Аналитика</b>\n\n<b>Неделя:</b> {week[0]} лидов · доход {money(week[1])} · расходы {money(week[2])} · прибыль {money(week[3])}\n<b>Месяц (потенциально):</b> {mo[0]} · доход {money(mo[1])} · расходы {money(mo[2])} · прибыль {money(mo[3])}\n<b>Месяц (выполнено):</b> {done[0]} · заработано {money(done[3])}\n\n<b>Лучшие офферы:</b>\n{top}")
@router.message(F.text=="⏰ Срочно")
async def urgent(m:Message):
    xs=[x for x in await db.list_leads(m.from_user.id,limit=1000) if x.due_at and x.due_at<=datetime.now(MOSCOW).replace(tzinfo=None)+timedelta(days=7) and x.status not in DONE|{"Отказ","Архив"}]
    await m.answer("<b>Срок в ближайшие 7 дней</b>\n\n"+("\n\n".join(lead_card(x) for x in xs) if xs else "Нет срочных задач."))

@router.message(F.document)
async def import_db(m:Message):
    """Владелец отправляет файл .db боту: база объединяется с текущей, дубли не создаются."""
    if not allowed(m.from_user.id): return
    if not (m.document.file_name or "").endswith(".db"):
        await m.answer("Чтобы объединить базу, отправьте файл с расширением .db"); return
    import tempfile
    from pathlib import Path
    from . import merge_db
    tmp=Path(tempfile.gettempdir())/f"import_{m.document.file_unique_id}.db"
    await bot.download(m.document,destination=tmp)
    try:
        target=settings.database_url.split(":///",1)[1]
        stats=merge_db.merge(str(tmp),target)
    except Exception as exc:
        await m.answer(f"Не смог объединить базу: {exc}"); return
    finally:
        tmp.unlink(missing_ok=True)
    await m.answer("✅ База объединена с текущей.\n\n"+"\n".join(f"{k}: {v}" for k,v in stats.items() if k!="backup")+"\n\nНовые записи уже видны в мини-аппе.")

scheduler=AsyncIOScheduler(timezone=MOSCOW); bot:Bot
async def deliver(rid):
    r=next((x for x in await db.pending_reminders() if x.id==rid),None)
    if r: 
        x=await db.get_lead(r.owner_id,r.lead_id); await bot.send_message(r.owner_id,f"⏰ <b>{r.message}</b>\n\n"+(lead_card(x) if x else "Лид удалён.")); await db.mark_reminder_sent(r.id)
async def create_reminder(x,uid,when,msg):
    r=await db.add_reminder(uid,x.id,msg,when)
    if when>datetime.now(): scheduler.add_job(deliver,"date",run_date=when,args=[r.id],id=f"reminder-{r.id}")
async def restore_reminders():
    for r in await db.pending_reminders():
        if r.remind_at>datetime.now(): scheduler.add_job(deliver,"date",run_date=r.remind_at,args=[r.id],id=f"reminder-{r.id}",replace_existing=True)
def db_file_path() -> str:
    return settings.database_url.split(":///",1)[1]

async def send_backup():
    from tempfile import TemporaryDirectory
    from pathlib import Path
    from aiogram.types import FSInputFile
    from aiogram.exceptions import TelegramNetworkError
    from .backup import snapshot_sqlite
    if not settings.owner_telegram_id:
        raise RuntimeError("Backup owner is not configured")
    with TemporaryDirectory(prefix="rko-backup-") as directory:
        path = str(Path(directory) / "rko_manager.db")
        await asyncio.to_thread(snapshot_sqlite, db_file_path(), path)
        stamp = datetime.now(MOSCOW).strftime("%d.%m.%Y %H:%M МСК")
        for attempt in range(3):
            try:
                await bot.send_document(settings.owner_telegram_id, FSInputFile(path, filename="rko_manager.db"),
                    caption=f"Резервная копия базы RKO · {stamp}")
                logging.info("Verified SQLite backup sent to owner")
                return
            except TelegramNetworkError:
                if attempt == 2: raise
                await asyncio.sleep(2 + attempt * 2)


async def send_backup_job():
    if settings.owner_telegram_id: await send_backup()


async def expire_job():
    n=await db.expire_due_leads(datetime.now(MOSCOW).replace(tzinfo=None))
    if n: logging.info("Срок прошёл, переведено в «Ожидание выплаты»: %s", n)


async def main():
    global bot
    if not settings.bot_token: raise RuntimeError("Заполните BOT_TOKEN в .env")
    from .bootstrap_restore import restore_initial_database
    await asyncio.to_thread(restore_initial_database, settings.database_url, settings.owner_telegram_id)
    await db.init_db(); bot=Bot(settings.bot_token,default=DefaultBotProperties(parse_mode="HTML")); dp=Dispatcher(); dp.include_router(router); scheduler.add_job(expire_job,"interval",minutes=5,id="expire_due"); scheduler.add_job(send_backup_job,"cron",hour="3,9,15,21",minute=0,id="automatic_backup",coalesce=True,max_instances=1,misfire_grace_time=3600)
    scheduler.start(); await restore_reminders()
    import os
    from aiohttp import web
    from aiogram.types import MenuButtonWebApp, WebAppInfo
    from . import webapp
    port=int(os.environ.get("PORT","8080"))
    runner=web.AppRunner(webapp.make_app(create_reminder, send_backup)); await runner.setup()
    await web.TCPSite(runner,"0.0.0.0",port).start(); logging.info("Mini App on port %s", port)
    if settings.webapp_base:
        try: await bot.set_chat_menu_button(menu_button=MenuButtonWebApp(text="Приложение",web_app=WebAppInfo(url=settings.webapp_base)))
        except Exception as exc: logging.warning("Не удалось поставить кнопку мини-аппа: %s", exc)
    from .client_bot import run_client_bot
    client_task = asyncio.create_task(run_client_bot(bot), name="public-client-bot")
    try:
        await dp.start_polling(bot)
    finally:
        client_task.cancel()
        await asyncio.gather(client_task, return_exceptions=True)
        await runner.cleanup()
if __name__=="__main__": logging.basicConfig(level=logging.INFO); asyncio.run(main())
