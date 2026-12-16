"""Server-side XEROSHARC text gateway. No CRM data or keys in client responses."""
import asyncio
import json
import re
import time
import httpx
from .config import settings

BASE_URL = "https://xerosharc.site/v1"
LIMIT = 1800
# Limit paid concurrency across all callers. No automatic retry of a billable request.
_slots = asyncio.Semaphore(2)

def configured():
    return bool(settings.xerosharc_api_key.strip())

def config_identity():
    return (settings.xerosharc_model.strip(), settings.xerosharc_protocol.strip().lower())

def parse_json(raw):
    if not isinstance(raw, str) or len(raw)>12000:
        return None
    raw=raw.strip()
    if raw.startswith("\x60\x60\x60json") and raw.endswith("\x60\x60\x60"):
        raw=raw[7:-3].strip()
    try:
        value=json.loads(raw)
    except (ValueError,TypeError):
        return None
    return value if isinstance(value,dict) else None

async def request_json(system, data):
    """Only callers with intentionally public input may use this gateway."""
    key=settings.xerosharc_api_key.strip()
    model,protocol=config_identity()
    if not key:
        return None,"not_configured"
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,100}",model) or protocol not in ("chat_completions","responses"):
        return None,"configuration_error"
    try:
        user=json.dumps(data,ensure_ascii=False,separators=(",",":"))
    except (TypeError,ValueError):
        return None,"invalid_input"
    if len(user)>16000:
        return None,"invalid_input"
    messages=[{"role":"system","content":system},{"role":"user","content":user}]
    if protocol=="responses":
        endpoint="/responses"
        payload={"model":model,"input":messages,"max_output_tokens":LIMIT,"store":False}
        if model.startswith("gpt-"):
            payload["reasoning"]={"effort":"low"}
    else:
        endpoint="/chat/completions"
        payload={"model":model,"messages":messages,"max_completion_tokens":LIMIT,"stream":False}
        if model.startswith("gpt-"):
            payload["reasoning_effort"]="low"
    try:
        # Fixed origin, no redirects, no env proxies, no response/body logging.
        async with asyncio.timeout(35):
            async with _slots:
                async with httpx.AsyncClient(timeout=30,follow_redirects=False,trust_env=False) as client:
                    async with client.stream("POST",BASE_URL+endpoint,headers={
                        "Authorization":"Bearer "+key,"Accept":"application/json"
                    },json=payload) as response:
                        if response.status_code in (401,403):
                            return None,"unauthorized"
                        if response.status_code in (402,429):
                            return None,"quota_or_rate_limit"
                        if response.status_code in (400,404,422):
                            return None,"model_or_protocol"
                        if response.status_code!=200:
                            return None,"unavailable"
                        body=bytearray()
                        async for chunk in response.aiter_bytes():
                            body.extend(chunk)
                            if len(body)>262144:
                                return None,"invalid_response"
        obj=json.loads(body)
        if not isinstance(obj,dict):
            return None,"invalid_response"
        if protocol=="responses":
            if obj.get("status") not in (None,"completed"):
                return None,"invalid_response"
            pieces=[part["text"] for message in obj.get("output",[]) if isinstance(message,dict) and message.get("type")=="message"
                    for part in message.get("content",[]) if isinstance(part,dict) and part.get("type")=="output_text" and isinstance(part.get("text"),str)]
            raw="\n".join(pieces)
        else:
            choice=obj["choices"][0]
            if choice.get("finish_reason") not in (None,"stop"):
                return None,"invalid_response"
            raw=choice["message"]["content"]
        value=parse_json(raw)
        return (value,"ok") if value is not None else (None,"invalid_response")
    except (httpx.HTTPError,TimeoutError,KeyError,IndexError,TypeError,ValueError):
        return None,"unavailable"


_health_lock=asyncio.Lock()
_health_cache=None

async def health():
    """One bounded synthetic call; cache for five minutes and do not log bodies."""
    global _health_cache
    if not configured():
        return "not_configured"
    identity=config_identity()
    async with _health_lock:
        if _health_cache and _health_cache[0]==identity and _health_cache[1]>time.monotonic():
            return _health_cache[2]
        value,status=await request_json(
            'Это проверка соединения. Верни только JSON {"ok":true}, никаких других данных.',
            {"probe":True})
        if status=="ok" and value!={"ok":True}:
            status="invalid_response"
        _health_cache=(identity,time.monotonic()+300,status)
        return status
