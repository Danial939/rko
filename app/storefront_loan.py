"""Separate verified promotion eligibility from a lender's product terms."""
import json
import re
from .storefront_sources import plain

LOAN = re.compile(r"мфо|микрозайм|микрокредит|займ|за[её]м", re.I)
EMPTY = {"new_customer":"unknown","min_amount":0,"min_days":0,"borrower":"","reviewed":False}

def is_loan(category, title=""):
    return bool(LOAN.search(str(category or "")+" "+str(title or "")))

def validate(value):
    if not isinstance(value,dict) or any(k not in EMPTY for k in value):
        raise ValueError("Проверьте требования к заёмщику")
    result = EMPTY | value
    if result["new_customer"] not in ("unknown","required","not_required"):
        raise ValueError("Уточните статус нового клиента")
    for key, maximum in (("min_amount",1000000),("min_days",3650)):
        v=result[key]
        if type(v) is not int or not 0<=v<=maximum:
            raise ValueError("Сумма и срок должны быть целыми неотрицательными числами")
    if type(result["reviewed"]) is not bool or not isinstance(result["borrower"],str) or len(result["borrower"])>1000:
        raise ValueError("Проверьте требования к заёмщику")
    result["borrower"]=result["borrower"].strip()
    return result

def stored(row):
    try:
        return validate(json.loads(row.get("loan_check_json") or "{}"))
    except (ValueError,TypeError):
        return EMPTY.copy()

def _action_texts(item, crm_action):
    # Only titles/descriptions of target actions. Never inspect reward/rate values.
    out=[]
    if isinstance(item,dict):
        rate=item.get("user_rate")
        groups=[item.get("target_actions"), rate.get("actions") if isinstance(rate,dict) else None]
        for group in groups:
            if not isinstance(group,list):
                continue
            for action in group[:30]:
                if not isinstance(action,dict):
                    continue
                target=action.get("target_action",action)
                if isinstance(target,dict):
                    s=" ".join(plain(target.get(k),2000) for k in ("title","description")).strip()
                    if s and s not in out:
                        out.append(s)
    if not out and isinstance(crm_action,str) and crm_action.strip():
        out.append(plain(crm_action,4000))
    return out

def suggest(item=None, crm_action=""):
    """Extract explicit minima only; conflicting alternatives require owner review."""
    texts=_action_texts(item,crm_action)
    result=EMPTY.copy()
    amounts=set()
    days=set()
    states=set()
    num=r"(\d{1,3}(?:[ \u00a0]\d{3})+|\d{1,7})"
    minimum=r"(?:от|не менее|минимум)\s*"
    for value in texts:
        s=value.casefold().replace("ё","е")
        if not re.search(r"не\s+(?:только\s+)?нов|не\s+перв",s) and re.search(r"нов(?:ый|ого|ым|ые|ых)\s+клиент|перв(?:ый|ого|ом)\s+за[йе]м|ранее\s+не\s+(?:получал|оформлял|брал)",s):
            states.add("required")
        if re.search(r"(?:новые и повторные|новых и повторных|новые и действующие|новых и действующих|повторные клиенты допускаются|не только новые клиенты)",s):
            states.add("not_required")
        elif re.search(r"повторн(?:ый|ого|ым|ые|ых)\s+клиент|действующ(?:ий|его|ие|их)\s+клиент",s):
            states.add("ambiguous")
        # Reject negatives and compensation language rather than guess.
        for clause in re.split(r"[\n;.!?]",s):
            if re.search(r"вознагражден|выплат|комисси|холд|сверк|погаш|удерж|не\s+должен|не\s+требуется",clause):
                continue
            for m in re.finditer(r"(?:сумм[ауы]\s+(?:за[йе]ма|микрозайма)|за[йе]м[ауы]?|микрозайм)\s*(?:на\s+сумму\s+)?(?:[:—-]\s*)?"+minimum+num+r"\s*(?:руб(?:лей|ля)?\.?|₽|р\b)",clause):
                n=int(re.sub(r"\s","",m.group(1)))
                if 0<n<=1000000: amounts.add(n)
            for m in re.finditer(r"(?:срок(?:ом)?\s+(?:за[йе]ма|микрозайма)|на\s+срок)\s*(?:[:—-]\s*)?"+minimum+r"(\d{1,4})\s*(?:дней|дня|день|суток)\b",clause):
                n=int(m.group(1))
                if 0<n<=3650: days.add(n)
    if len(states)==1 and "ambiguous" not in states: result["new_customer"]=next(iter(states))
    if len(amounts)==1: result["min_amount"]=next(iter(amounts))
    if len(days)==1: result["min_days"]=next(iter(days))
    return result

def public(row):
    value=stored(row)
    if not value["reviewed"]:
        return {k:v for k,v in EMPTY.items() if k!="reviewed"}
    return {k:v for k,v in value.items() if k!="reviewed"}
