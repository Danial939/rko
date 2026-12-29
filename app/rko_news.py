"""Owner-only RKO news. Public sources, separate state, no CRM reads."""
import argparse
import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import fcntl
import json
from html.parser import HTMLParser
import logging
import os
from pathlib import Path
import re
import sys
import tempfile
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET
from zoneinfo import ZoneInfo

import httpx

log = logging.getLogger(__name__)
MSK = ZoneInfo("Europe/Moscow")
CHANNELS = {"rkogroup": "RKO GROUP", "fincpanetworkru": "FinCPA", "rko_partner": "РКО‑Партнер"}
FEEDS = ("https://www.cbr.ru/rss/eventrss", "https://www.cbr.ru/rss/RssPress")
ENGINE = Path("/opt/last30days/scripts/last30days.py")
STATE = Path("/app/data/.rko-news-state.json")
PUB_LIMIT = 1024 * 1024
WINDOW_DAYS = 30
MAX_ITEMS = 5
TARGET = "Расчётный счёт РКО, регистрация бизнеса, новые условия и выплаты партнёрских программ RKO GROUP, FinCPA и РКО-Партнер в России"
TERMS = re.compile(r"\bрко\b|расч[её]тн\w+\s+сч[её]т|регбиз|регистраци\w+\s+(бизнеса|ип|ооо)|цифров\w+\s+рубл|акты за|трафик из telegram|реклам\w+.{0,75}(?:telegram|youtube)", re.I)
UPDATE = re.compile(r"измен|обнов|приостан|возобнов|выплат\w+\s+за|акт\w*\s+за|повыс|сниз|льгот|огранич|продл|заверш|пересмотр|закрыва|перенос|отмен|добавил|стартует|запуска", re.I)
IMPACT = (
    (re.compile(r"приостан|стоп|пауз", re.I), "Проверь, принимают ли заявки, прежде чем отправлять лид."),
    (re.compile(r"\bакт(?:ы|а|ов|ам)?\b|\bвыплат", re.I), "Проверь акт и статус выплаты в кабинете."),
    (re.compile(r"реклам|трафик", re.I), "Перепроверь разрешённые источники трафика по офферу."),
    (re.compile(r"тариф|услови|целев|ставк", re.I), "Сверь карточку оффера перед запуском."),
)


@dataclass(frozen=True)
class Item:
    source: str
    url: str
    date: datetime
    text: str
    views: int = 0


def clean(text):
    return " ".join(re.sub(r"https?://\S+|(?:t\.me|www\.)/\S+|(?<!\w)@\w+", "", text).split())


class PublicTelegram(HTMLParser):
    def __init__(self, channel):
        super().__init__(convert_charrefs=True)
        self.channel, self.post, self.date = channel, "", ""
        self.level, self.parts, self.items = 0, [], []
        self.views, self.in_views = [], False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        post = attrs.get("data-post", "")
        if tag == "div" and post:
            self.finish()
            if re.fullmatch(re.escape(self.channel) + r"/[0-9]+", post):
                self.post = post
        if not self.post:
            return
        if tag == "time" and attrs.get("datetime") and not self.date:
            self.date = attrs["datetime"]
        if tag == "div":
            if self.level:
                self.level += 1
            elif "tgme_widget_message_text" in attrs.get("class", "").split():
                self.level = 1
        if tag == "span" and "tgme_widget_message_views" in attrs.get("class", "").split():
            self.in_views = True
        if self.level and tag in {"br", "p", "li"}:
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if self.level and tag == "div":
            self.level -= 1
        if self.in_views and tag == "span":
            self.in_views = False

    def handle_data(self, data):
        if self.level:
            self.parts.append(data)
        if self.in_views:
            self.views.append(data)

    def finish(self):
        try:
            date = datetime.fromisoformat(self.date)
            text = clean("".join(self.parts))
            if self.post and date.tzinfo and text:
                metric = re.fullmatch(r"([0-9]{1,9}(?:[.,][0-9]+)?)([kKmM]?)", "".join(self.views).strip())
                views = int(float(metric[1].replace(",", ".")) * {"": 1, "k": 1000, "m": 1000000}[metric[2].lower()]) if metric else 0
                self.items.append(Item(CHANNELS[self.channel], "https://t.me/" + self.post, date, text, views))
        except ValueError:
            pass
        self.post, self.date, self.level, self.parts = "", "", 0, []
        self.views, self.in_views = [], False


def cbr_item_url(url):
    p = urlsplit(url)
    return p.scheme == "https" and p.netloc in {"www.cbr.ru", "cbr.ru"} and p.path.lower().startswith("/press/")


def parse_feed(source_url, content):
    if source_url in FEEDS:
        if b"<!DOCTYPE" in content.upper() or b"<!ENTITY" in content.upper():
            return []
        rows = []
        for row in ET.fromstring(content).findall("./channel/item"):
            try:
                url = (row.findtext("link") or "").strip().replace("http://", "https://", 1)
                title = clean(row.findtext("title") or "")
                stamp = parsedate_to_datetime(row.findtext("pubDate") or "")
                if cbr_item_url(url) and title and stamp.tzinfo:
                    rows.append(Item("Банк России", url, stamp, title))
            except (TypeError, ValueError):
                continue
        return rows
    parser = PublicTelegram(urlsplit(source_url).path.rsplit("/", 1)[1])
    parser.feed(content.decode("utf-8", "replace"))
    parser.close()
    parser.finish()
    return parser.items


async def source_rows(client, url):
    try:
        # Fixed URLs, no arbitrary redirects, cookies, database access or models.
        async with client.stream("GET", url, follow_redirects=False) as response:
            response.raise_for_status()
            content = bytearray()
            async for chunk in response.aiter_bytes(chunk_size=16384):
                content.extend(chunk)
                if len(content) > PUB_LIMIT:
                    raise ValueError("Publication exceeds size limit")
        return parse_feed(url, bytes(content))
    except (httpx.HTTPError, ET.ParseError, ValueError) as exc:
        log.warning("RKO news public source unavailable: %s (%s)", url, type(exc).__name__)
        return []


def verified_links(report):
    """Prefer Last30Days signals only after independently checking the same URL."""
    if not isinstance(report, dict) or not isinstance(report.get("results"), list):
        return set()
    links = set()
    for row in report["results"][:20]:
        if not isinstance(row, dict) or not isinstance(row.get("url"), str):
            continue
        url = row["url"].replace("https://t.me/s/", "https://t.me/", 1)
        if re.fullmatch(r"https://t\.me/(" + "|".join(CHANNELS) + r")/[0-9]+", url) or cbr_item_url(url):
            links.add(url)
    return links


async def engine_signals(engine=ENGINE):
    if not engine.is_file():
        return set()
    with tempfile.TemporaryDirectory(prefix="rko-news-") as home:
        env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": home, "XDG_CONFIG_HOME": home,
            "LANG": "C.UTF-8", "FROM_BROWSER": "off", "BROWSER_CONSENT": "false",
            "LAST30DAYS_ENGINE": "python", "LAST30DAYS_NO_STAR_PROMPT": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        # The container runs the app as root; the public search process runs as nobody.
        # It gets neither parent credentials nor the production working directory.
        drop = {}
        if sys.platform == "linux" and os.geteuid() == 0:
            os.chown(home, 65534, 65534)
            drop = {"user": 65534, "group": 65534, "extra_groups": []}
        process = None
        try:
            process = await asyncio.create_subprocess_exec(
                sys.executable, "-B", str(engine), "--research-only",
                "--no-research-persistence", "--no-browser-cookies", "--no-verify-freshness",
                "--web-backend", "keyless", "--search", "web", "--days", str(WINDOW_DAYS),
                "--max-results", "15", "--quick", "--emit", "json", TARGET,
                cwd=home, env=env, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL, **drop,
            )
            output, _ = await asyncio.wait_for(process.communicate(), timeout=45)
            if process.returncode:
                log.info("RKO news: Last30Days returned no usable report")
                return set()
            links = verified_links(json.loads(output)) if len(output) < PUB_LIMIT else set()
            log.info("RKO news: Last30Days official candidates=%d", len(links))
            return links
        except (OSError, ValueError, TimeoutError) as exc:
            if process and process.returncode is None:
                process.kill()
                await process.wait()
            log.warning("RKO news: Last30Days unavailable (%s); using official feeds", type(exc).__name__)
            return set()


async def telegram_rows(client, channel, deep=False):
    base = "https://t.me/s/" + channel
    rows = await source_rows(client, base)
    if not deep:
        return rows
    prior = list(rows)
    threshold = datetime.now(timezone.utc) - timedelta(days=WINDOW_DAYS)
    for _ in range(3):
        if not prior or min(row.date for row in prior) < threshold:
            break
        earliest = min(int(row.url.rsplit("/", 1)[1]) for row in prior)
        prior = await source_rows(client, base + "?before=" + str(earliest))
        rows.extend(prior)
    return rows


async def collect(deep=False):
    async with httpx.AsyncClient(
        timeout=9, trust_env=False, headers={"User-Agent": "Mozilla/5.0 (compatible; RKO-news/1.0)"}
    ) as client:
        results = await asyncio.gather(
            engine_signals(), *(telegram_rows(client, channel, deep) for channel in CHANNELS),
            *(source_rows(client, url) for url in FEEDS),
        )
    return [item for group in results[1:] for item in group], results[0]


def choose(items, sent, now, ranked_links, since=None):
    cutoff = max(now - timedelta(days=WINDOW_DAYS),
                 since - timedelta(days=2) if since else now - timedelta(days=2))
    candidates = {}
    for item in items:
        # Exclude old or undated results, general promotions and unrelated MFO/debit campaigns.
        if item.url in sent or not cutoff <= item.date <= now + timedelta(minutes=10):
            continue
        if not (TERMS.search(item.text) and UPDATE.search(item.text)):
            continue
        if re.search(r"\b(эпизод|серия)\s*\d|поздравляем с|напоминаем нашим агентам о части офферов", item.text, re.I):
            continue
        candidates[item.url] = item
    return sorted(candidates.values(), key=lambda x: (x.url in ranked_links, x.date.astimezone(MSK).date(), x.views, x.date), reverse=True)[:MAX_ITEMS]


def format_item(item, limit=205):
    summary = item.text[:limit].rsplit(" ", 1)[0] + "…" if len(item.text) > limit else item.text
    impact = next((note for pattern, note in IMPACT if pattern.search(item.text)), None)
    return (f"{item.date.astimezone(MSK):%d.%m} · {item.source}\n{summary}"
            + (f"\n{impact}" if impact else "") + "\n" + item.url)


def format_digest(items, now):
    return "\n\n".join(["📰 РКО • " + now.astimezone(MSK).strftime("%d.%m.%Y"),
                          *(format_item(item) for item in items)])


# Limited-time onboarding test: only the not-yet-reported official update.
INITIAL_URL = "https://t.me/rkogroup/1828"
PREVIOUSLY_REPORTED = ("https://t.me/rkogroup/1838", "https://t.me/rkogroup/1834",
                       "https://www.cbr.ru/press/event/?id=33120")
INITIAL_TEXT = "Ozon Банк (регбиз): условия акции действуют до 31 декабря. ПСБ РКО изменил параметры для Ярославля. Перепроверь карточки перед запуском."


def evening_text(rows, sent, fresh, now, ranked):
    sent_today = {url for url, stamp in sent.items()
                  if not stamp.startswith("pending:") and datetime.fromisoformat(stamp).astimezone(MSK).date() == now.astimezone(MSK).date()}
    todays = {row.url: row for row in rows if row.url in sent_today}
    today = sorted(todays.values(), key=lambda row: row.date, reverse=True)[:3]
    month = choose(rows, {url: "" for url in todays.keys() | {row.url for row in fresh}},
                   now, ranked, since=now - timedelta(days=WINDOW_DAYS))[:3]
    lines = ["🌙 РКО • вечерний отчёт " + now.astimezone(MSK).strftime("%d.%m.%Y"),
             "Что из присланного сегодня важно:"]
    lines += [format_item(row, 130) for row in today] or ["Новых подтверждённых новостей в личку сегодня не было."]
    if fresh:
        lines += ["Новое к 23:00:", *(format_item(row, 128) for row in fresh)]
    lines += ["Контекст 30 дней по доступным первоисточникам:"]
    lines += [format_item(row, 130) for row in month] or ["Отдельных важных публикаций в доступной подборке нет."]
    lines += ["Перед следующим запуском проверь изменившиеся карточки офферов, разрешённые каналы и статусы заявок в кабинете партнёрки."]
    return "\n\n".join(lines)


def load_state(state_file):
    if not state_file.exists():
        return {}, None
    data = json.loads(state_file.read_text(encoding="utf-8"))
    sent = data["sent"]
    if not isinstance(sent, dict) or any(not isinstance(key, str) or not isinstance(v, str) for key, v in sent.items()):
        raise ValueError("Invalid news state")
    since = datetime.fromisoformat(data["checked_until"]) if data.get("checked_until") else None
    return sent, since


def save_state(state_file, sent, since, receipt=None):
    if receipt is None and state_file.exists():
        receipt = json.loads(state_file.read_text(encoding="utf-8")).get("last_receipt")
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=state_file.parent, delete=False) as fh:
        try:
            json.dump({"sent": sent, "checked_until": since.isoformat() if since else None,
                       "last_receipt": receipt}, fh)
            fh.flush()
            os.fsync(fh.fileno())
            os.replace(fh.name, state_file)
        finally:
            Path(fh.name).unlink(missing_ok=True)


async def deliver(bot, owner, items, state_file=STATE, now=None, *, report=None, report_key=None, prior_seen=()):
    if not isinstance(owner, int) or owner <= 0 or (not items and not (report and report_key)):
        return False
    now = now or datetime.now(timezone.utc)
    state_file.parent.mkdir(parents=True, exist_ok=True)
    lock = state_file.with_suffix(".lock")
    with lock.open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        sent, since = load_state(state_file)
        items = [item for item in items if item.url not in sent][:MAX_ITEMS]
        if (report_key and report_key in sent) or (not items and not report):
            return False
        me = await bot.get_me()
        if (me.username or "").casefold() != "clientrkobot":
            log.warning("RKO news not sent: wrong bot")
            return False
        from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
        try:
            chat = await bot.get_chat(owner)
        except (TelegramBadRequest, TelegramForbiddenError) as exc:
            log.warning("RKO news private chat unavailable: %s; owner may need to start @clientrkobot", type(exc).__name__)
            return False
        if chat.type != "private" or chat.id != owner:
            log.warning("RKO news not sent: private recipient did not match owner")
            return False
        # Telegram has no send idempotency key. Reserve before send so an ambiguous
        # network failure cannot cause the same digest to be sent on restart.
        sent = {url: timestamp for url, timestamp in sent.items()
                if now - datetime.fromisoformat(timestamp.removeprefix("pending:")) < timedelta(days=45)}
        sent.update({url: now.isoformat() for url in prior_seen if url not in sent})
        keys = [item.url for item in items] + ([report_key] if report_key else [])
        sent.update({key: "pending:" + now.isoformat() for key in keys})
        save_state(state_file, sent, since)
        msg = await bot.send_message(owner, report or format_digest(items, now), disable_web_page_preview=True)
        if msg.chat.type != "private" or msg.chat.id != owner or not msg.message_id:
            raise RuntimeError("Unexpected Telegram delivery receipt")
        sent.update({key: now.isoformat() for key in keys})
        save_state(state_file, sent, now if items else since,
                   receipt={"message_id": msg.message_id, "mode": "evening" if report_key else "update",
                            "accepted_at": now.isoformat()})
        log.info("RKO news private delivery confirmed: %s (%d item(s))", "evening" if report_key else "update", len(items))
        return True


async def news_job(owner, client_token, mode="hourly"):
    from aiogram import Bot

    now = datetime.now(timezone.utc)
    try:
        sent, since = load_state(STATE)
        report = report_key = None
        if mode == "initial":
            if sent or now.astimezone(MSK).date().isoformat() not in {"2026-12-29", "2026-12-30"}:
                return
            async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
                rows = await source_rows(client, "https://t.me/s/rkogroup?before=1829")
            items = [Item(row.source, row.url, row.date, INITIAL_TEXT)
                     for row in rows if row.url == INITIAL_URL]
            if not items:
                return
        elif mode == "evening":
            report_key = "evening:" + now.astimezone(MSK).date().isoformat()
            if report_key in sent:
                return
            rows, ranked = await collect(deep=True)
            if not rows:
                log.warning("RKO news evening: all official feeds unavailable; no report sent")
                return
            items = choose(rows, sent, now, ranked, since)[:3]
            report = evening_text(rows, sent, items, now, ranked)
        else:
            rows, ranked = await collect()
            items = choose(rows, sent, now, ranked, since)
            if not items:
                log.info("RKO news: no new verified items")
                return
        async with Bot(client_token) as bot:
            await deliver(bot, owner, items, now=now, report=report, report_key=report_key,
                          prior_seen=PREVIOUSLY_REPORTED if mode == "initial" else ())
    except Exception as exc:
        log.warning("RKO news job did not confirm delivery (%s)", type(exc).__name__)


def register_news(scheduler, settings):
    if not settings.rko_news_enabled or not settings.owner_telegram_id or not settings.client_bot_token:
        return
    args = [settings.owner_telegram_id, settings.client_bot_token]
    policy = dict(timezone=MSK, coalesce=True, max_instances=1, misfire_grace_time=600)
    scheduler.add_job(news_job, "cron", hour="0-22", minute=0, id="rko_owner_news", args=args, **policy)
    scheduler.add_job(news_job, "cron", hour=23, minute=0, id="rko_owner_news_evening", args=[*args, "evening"], **policy)
    scheduler.add_job(news_job, "date", id="rko_owner_news_first", args=[*args, "initial"])
    log.info("RKO news scheduled hourly with a 23:00 MSK owner-only report")


async def preview():
    now = datetime.now(timezone.utc)
    rows, ranked = await collect()
    items = choose(rows, {}, now, ranked)
    print(f"Official items scanned: {len(rows)}; Last30Days corroborated: {len(ranked)}; selected: {len(items)}")
    if items:
        print(format_digest(items, now))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Preview official RKO news; never send Telegram messages")
    parser.add_argument("--preview", required=True, action="store_true")
    parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    asyncio.run(preview())
