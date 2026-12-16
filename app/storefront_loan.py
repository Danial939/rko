"""Separate verified promotion eligibility from a lender's product terms."""
import json
import re
from .storefront_sources import plain

LOAN = re.compile(r"мфо|микрозайм|микрокредит|займ|за[её]м", re.I)
EMPTY = {"new_customer":"unknown","min_amount":0,"min_days":0,"borrower":"","offer_notes":"","account_rule":"","reviewed":False}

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
    if not isinstance(result["offer_notes"],str) or len(result["offer_notes"])>500:
        raise ValueError("Проверьте дополнительные условия предложения")
    if result["account_rule"] not in ("","no_active_account","no_active_card","never_account","never_card"):
        raise ValueError("Проверьте ограничение по продуктам банка")
    result["offer_notes"]=result["offer_notes"].strip()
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
        # Prefer the account-specific action list over the generic catalog list.
        custom=rate.get("actions") if isinstance(rate,dict) else None
        groups=[custom] if isinstance(custom,list) and custom else [item.get("target_actions")]
        for group in groups:
            if not isinstance(group,list):
                continue
            for action in group[:30]:
                if isinstance(action,str):
                    s=plain(action,2000)
                    if s and s not in out: out.append(s)
                    continue
                if not isinstance(action,dict):
                    continue
                target=action.get("target_action",action)
                if isinstance(target,dict):
                    parts=[plain(target.get(k),2000) for k in ("title","description")]
                    if target is not action:
                        parts.extend(plain(action.get(k),2000) for k in ("description","conditions","requirements"))
                    s="; ".join(dict.fromkeys(x for x in parts if x)).strip()
                    if s and s not in out:
                        out.append(s)
    if not out and isinstance(crm_action,str) and crm_action.strip():
        out.append(plain(crm_action,4000))
    return out

def suggest(item=None, crm_action="", loan=True):
    """Extract explicit minima only; conflicting alternatives require owner review."""
    texts=_action_texts(item,crm_action)
    result=EMPTY.copy()
    amounts=set()
    days=set()
    exact_days=set()
    states=set()
    account_rules=set()
    account_periods=set()
    action_notes=set()
    num=r"(\d{1,3}(?:[ \u00a0]\d{3})+|\d{1,7})"
    minimum=r"(?:от|не менее|не меньше|минимум)\s*"
    for value in texts:
        s=value.casefold().replace("ё","е").replace("\u202f"," ").replace("\u00a0"," ")
        if not re.search(r"не\s+(?:только\s+)?нов|не\s+перв",s) and re.search(r"нов(?:ый|ого|ому|ым|ые|ых)\s+(?:клиент|заемщик)|перв(?:ый|ого|ом)\s+за[йе]м|ранее\s+не\s+(?:получал|оформлял|брал)",s):
            states.add("required")
        if re.search(r"(?:новые и повторные|новых и повторных|новые и действующие|новых и действующих|повторные клиенты допускаются|не только новые клиенты)",s):
            states.add("not_required")
        elif re.search(r"повторн(?:ый|ого|ому|ым|ые|ых)\s+клиент|действующ(?:ий|его|ие|их)\s+клиент",s):
            states.add("ambiguous")
        # Explicit bank eligibility only, never infer from a generic new-client label.
        if not loan:
            for clause in re.split(r"[\n;.!?]",s):
                if re.search(r"вознагражден|выплат|холд|сверк|срез|кроме|исключ|или|либо|не требуется",clause):
                    continue
                period=re.search(r"не\s+(?:имел|открывал|оформлял)\w*\s+(?:действующ\w+\s+|банковск\w+\s+|дебетов\w+\s+|расчетн\w+\s+){0,2}(счет\w*|карт\w*)\s+(?:в\s+банке\s+)?(?:в\s+течение\s+)?(?:последн\w+\s+|предыдущ\w+\s+)?(\d{1,3})\s*(дней|дня|день|месяцев|месяца|месяц|лет|года|год)\b",clause)
                if period:
                    obj="счёт" if period.group(1).startswith("счет") else "карту"
                    account_periods.add("Не иметь "+obj+" этого банка за последние "+period.group(2)+" "+period.group(3)+".")
                if re.search(r"\bактивация\s+карты\b|\bактивировать\s+карту\b",clause) and not re.search(r"\d|не\s+актив|без\s+актив",clause): action_notes.add("Активация карты предусмотрена условиями предложения.")
                if re.search(r"\bперв(?:ая|ую)\s+покупк|\bперв(?:ая|ую)\s+оплат",clause) and not re.search(r"\d|не\s+соверш|без\s+покуп",clause): action_notes.add("По условиям предложения требуется первая покупка по карте.")
                if re.search(r"\d|месяц|год|недел|дн(?:ей|я)|суток|кроме|исключ|или|либо|вознагражден|выплат",clause):
                    continue
                if re.search(r"не\s+(?:имел|открывал|оформлял)\w*\s+(?:ранее\s+)?(?:банковск\w+\s+|расчетн\w+\s+|дебетов\w+\s+)?счет",clause): account_rules.add("never_account")
                elif re.search(r"(?:не\s+иметь|не\s+имеет|не\s+имеющий|нет|отсутствие)\s+(?:действующ\w+\s+|открыт\w+\s+|расчетн\w+\s+|банковск\w+\s+){0,3}счет",clause): account_rules.add("no_active_account")
                if re.search(r"не\s+(?:имел|оформлял|получал)\w*\s+(?:ранее\s+)?(?:дебетов\w+\s+|банковск\w+\s+)?карт",clause): account_rules.add("never_card")
                elif re.search(r"(?:не\s+иметь|не\s+имеет|не\s+имеющий|нет|отсутствие)\s+(?:действующ\w+\s+|дебетов\w+\s+|банковск\w+\s+){0,3}карт",clause): account_rules.add("no_active_card")
            continue
        # Reject negatives and compensation language rather than guess.
        s=re.sub(r"\bтыс\.(?=\s)", "тыс",s)
        for clause in re.split(r"[\n;.!?]",s):
            if re.search(r"вознагражден|выплат|комисси|холд|сверк|погаш|удерж|не\s+должен|не\s+требуется",clause):
                continue
            for m in re.finditer(r"(?:сумм[ауы]\s+(?:за[йе]ма|микрозайма)|за[йе]м[ауы]?|микрозайм)\s*(?:на\s+сумму\s+)?(?:[:—-]\s*)?"+minimum+num+r"\s*(?:руб(?:лей|ля)?\.?|₽|р\b)",clause):
                n=int(re.sub(r"\s","",m.group(1)))
                if 0<n<=1000000: amounts.add(n)
            loan_context=bool(LOAN.search(clause))
            # Explicit minima in a known loan offer; no guesses from reward fields.
            for m in re.finditer(r"минимальн\w+\s+сумм\w*(?:\s+(?:за[йе]ма|микрозайма))?\s*(?:[:—-]\s*)?(?:от\s+|не\s+менее\s+|не\s+меньше\s+)?"+num+r"\s*(?:руб(?:лей|ля)?\.?|₽|р\b)",clause):
                n=int(re.sub(r"\s","",m.group(1)))
                if 0<n<=1000000: amounts.add(n)
            for m in re.finditer(r"(?:сумм[ауы]\s+(?:за[йе]ма|микрозайма)|за[йе]м[ауы]?|микрозайм|минимальн\w+\s+сумм\w*)\s*(?:на\s+сумму\s+)?(?:[:—-]\s*)?"+minimum+r"(\d{1,3}(?:[.,]\d{1,2})?)\s*тыс\.?\s*(?:руб(?:лей|ля)?\.?|₽|р\b)",clause):
                n=int(float(m.group(1).replace(",","."))*1000)
                if 0<n<=1000000: amounts.add(n)
            if loan_context:
                for m in re.finditer(r"на\s+сумму\s+"+minimum+num+r"\s*(?:руб(?:лей|ля)?\.?|₽|р\b)",clause):
                    n=int(re.sub(r"\s","",m.group(1)))
                    if 0<n<=1000000: amounts.add(n)
            term=r"(?:минимальн\w+\s+срок(?:\s+(?:за[йе]ма|микрозайма))?|срок(?:ом)?\s+(?:за[йе]ма|микрозайма)"+(r"|на\s+срок|сроком|на" if loan_context else "")+r")\s*(?:[:—-]\s*)?"
            for m in re.finditer(term+minimum+r"(\d{1,4})\s*(?:дней|дня|день|суток)\b",clause):
                n=int(m.group(1))
                if 0<n<=3650: days.add(n)
            for m in re.finditer(term+r"(\d{1,4})\s*(?:дней|дня|день|суток)\b",clause):
                n=int(m.group(1))
                if 0<n<=3650:
                    if re.match(r"минимальн",m.group(0)): days.add(n)
                    else: exact_days.add(n)
    if len(states)==1 and "ambiguous" not in states: result["new_customer"]=next(iter(states))
    if len(account_rules)==1 and not account_periods: result["account_rule"]=next(iter(account_rules))
    if not loan and len(texts)==1:
        notes = (list(account_periods) if len(account_periods)==1 and not account_rules else [])+sorted(action_notes)
        result["offer_notes"]=" ".join(notes)
    if len(amounts)==1: result["min_amount"]=next(iter(amounts))
    if len(days)==1 and not exact_days: result["min_days"]=next(iter(days))
    if len(exact_days)==1 and not days: result["offer_notes"]="Срок по предложению: "+str(next(iter(exact_days)))+" дн."
    return result

def public(row):
    value=stored(row)
    if not value["reviewed"]:
        return {k:v for k,v in EMPTY.items() if k!="reviewed"}
    return {k:v for k,v in value.items() if k!="reviewed"}


# Bondarev Finance's own eligibility policy, not the lender's minimum tariff.
# Apply to all loans, including older reviewed publications, without rewriting
# the saved original requirements. A stricter explicitly confirmed minimum wins.
MIN_PARTICIPATION_AMOUNT = 5000
MIN_PARTICIPATION_DAYS = 5

def participation(value, loan=True):
    result=validate(value)
    if not loan:
        return result
    result["new_customer"]="required"
    result["min_amount"]=max(MIN_PARTICIPATION_AMOUNT,result["min_amount"])
    result["min_days"]=max(MIN_PARTICIPATION_DAYS,result["min_days"])
    exact=re.findall(r"Срок по предложению:\s*(\d{1,4})\s*дн\.",result["offer_notes"],re.I)
    if len(set(exact))==1 and int(exact[0])>=MIN_PARTICIPATION_DAYS:
        result["min_days"]=max(result["min_days"],int(exact[0]))
    return result

def participation_conflict(value):
    """Do not show incompatible exact-term offers as satisfying the policy."""
    result=participation(value)
    exact=re.findall(r"Срок по предложению:\s*(\d{1,4})\s*дн\.",result["offer_notes"],re.I)
    return bool(exact and (len(set(exact))!=1 or int(exact[0])<result["min_days"]))

def merge_explicit_crm_minima(value, crm_action=""):
    """Read only explicit structured minima from the existing offer's CD.
    Do not copy raw partner instructions into public requirements.
    """
    result=validate(value)
    actual=suggest(crm_action=crm_action,loan=True)
    for k in ("min_amount","min_days"):
        result[k]=max(result[k],actual[k])
    exact=actual["offer_notes"]
    if exact and exact not in result["offer_notes"]:
        notes=(exact+"\n"+result["offer_notes"]).strip()
        # Prioritize the exact term, retaining the existing notes when possible.
        result["offer_notes"]=notes if len(notes)<=500 else exact
    return result

def participation_public(row, loan=False, crm_action=""):
    result=public(row)
    if not loan:
        return result
    # Defaults are the owner's cooperation criteria even if lender conditions
    # have not yet been reviewed. Do not expose unreviewed extra conditions.
    value=participation(merge_explicit_crm_minima({**result,"reviewed":stored(row)["reviewed"]},crm_action),True)
    return {k:v for k,v in value.items() if k!="reviewed"}
