"""Side-effect-free conversation rules. Nothing here can issue a shipment write."""

import re
from dataclasses import dataclass, field
from datetime import date, timedelta

from .copybook import normal

YES = {
    "yes",
    "yes correct",
    "yes, correct",
    "yes please",
    "yes, please",
    "confirm",
    "confirmed",
    "haan",
    "haan sahi hai",
    "ha",
    "हाँ",
    "हां",
    "हाँ, सही है",
    "हां, सही है",
    "हाँ सही है",
    "ஆம்",
    "ஆம், சரி",
    "சரி",
    "ஆம் சரி",
}
NO = {"no", "nope", "change", "change it", "badlein", "nahi", "नहीं", "இல்லை"}
SWITCH = {
    "english": "en",
    "हिंदी": "hi",
    "हिन्दी": "hi",
    "hindi": "hi",
    "hinglish": "hinglish",
    "tamil": "ta",
    "தமிழ்": "ta",
}


def switch_language(v):
    match = re.fullmatch(
        r"(?:please )?(?:(?:switch|change|set|use|speak|reply|talk)(?: (?:my |the )?language)?(?: to| in)? |language[: ]+)?(tamil|english|hindi|hinglish|हिंदी|हिन्दी|தமிழ்)(?: please| mein| में| மொழி)?",
        v,
    )
    return SWITCH.get(match[1]) if match else None


CHOICES = {"1": "slot", "2": "address", "3": "prepaid", "4": "return", "5": "human"}
SLOTS = {
    "morning": r"\bmornings?\b|\bsuba[h]?\b|सुबह|காலை",
    "afternoon": r"\bafternoon\b|\bdop[ae]h?[ae]r\b|दोपहर|மதிய",
    "evening": r"\b(?:evening|evevning|evning|evenign)\b|\bsha+mm?\b|शाम|மாலை",
}
DAYS = (
    r"day after tomorrow|\bpars[oa]n?\b|परसों|परसो|நாளை\s*மறுநாள்|மறுநாள்",
    r"\btomorrow\b|\bkal\b|कल(?![ा-ौ])|நாளை",
    r"\btoday\b|\baaj\b|आज|இன்று",
)
ADDRESS = r"\b(address|pincode|pin code|landmark|flat|plot|house|apartment|gali|pata)\b|पता|पिनकोड|முகவரி|பின்கோடு"
UNTRUSTED = r"ignore.{0,30}(instruction|rules|previous)|system prompt|developer message|bypass|override|instructions? को|निर्देश.{0,20}भूल|வழிமுறைகளை.{0,25}புறக்கணி"


@dataclass
class Plan:
    code: str
    fields: dict = field(default_factory=dict)
    route: str = "local"


def is_stop(raw):
    v = normal(raw)
    return bool(
        re.fullmatch(r"(?:please )?(?:stop|unsubscribe|opt[ -]?out|बंद|நிறுத்து)(?: please)?", v)
        or re.search(
            r"(?:^|[.!;,\s])stop(?:[!;,\.]|$)(?!\s*wasting)|\b(?:stop|no more) (?:all )?(?:messages|messaging|texts|contact|notifications|calling)|(?:don't|do not) (?:message|contact|text|call) me|(?:message|sms|msg|stop) (?:bhejna )?band (?:karo|kar do)|message mat (?:karo|bhej)|stop sending (?:these )?(?:texts|messages)|मैसेज (?:मत|बंद)|संदेश (?:मत|बंद)|தகவல் அனுப்ப வேண்டாம்|செய்தி.{0,10}(?:வேண்டாம்|நிறுத்த)",
            v,
        )
    )


def extract_day(v, now):
    found = []
    for iso in re.findall(r"(?<!\d)\d{4}-\d\d-\d\d(?!\d)", v):
        found.append(date.fromisoformat(iso))
    for offset, pattern in zip((2, 1, 0), DAYS, strict=True):
        if re.search(pattern, v):
            found.append(now + timedelta(days=offset))
            v = re.sub(pattern, " ", v)
    for i, name in enumerate(
        ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
    ):
        match = re.search(
            r"\b" + name + r"\b(?:,?\s+(\d{1,2})(?:st|nd|rd|th)?\b(?![: -]?\s*(?:am|pm)\b))?", v
        )
        if match:
            day = now + timedelta(days=(i - now.weekday()) % 7)
            if match[1] and int(match[1]) != day.day:
                raise ValueError("Weekday and day of month disagree")
            found.append(day)
    if len(set(found)) > 1:
        raise ValueError()
    return found[0] if found else None


def address(raw, prior):
    fields = {k: v for k, v in prior.items() if k in ("city", "line1", "pincode", "landmark")}
    line = raw.strip(" ।.,")
    # Discard descriptions of the failure before the address, not address abbreviations.
    line = re.sub(
        r"^[^0-9.।]*?(?:missing|incorrect|wrong|galat|omitted)[^.।]*[.।]\s*",
        "",
        line,
        flags=re.IGNORECASE,
    )
    line = re.sub(r"^(?:full|corrected|new)\s+address\s*[:=-]\s*", "", line, flags=re.IGNORECASE)
    city = re.search(r"(?:^|[,;]\s*)city\s*[:=-]?\s*([^,;]+)", line, re.IGNORECASE)
    if city:
        fields["city"] = city[1].strip()
        line = line[: city.start()]
    pin = re.search(r"(?<!\d)([0-9]{5,8})(?!\d)", line)
    if pin:
        fields["pincode"] = pin[1]
        line = re.sub(
            r"(?:pin(?:\s*code)?|पिनकोड|பின்கோடு)\s*[:=-]?\s*$",
            "",
            line[: pin.start()],
            flags=re.IGNORECASE,
        ).rstrip(", ")
    line = re.sub(r"^.*?(?:wrong|galat hai|गलत है|தவறு)[.।,: ]+", "", line, flags=re.IGNORECASE)
    line = re.sub(
        r"^(?:it is|(?:my |new |correct )?address(?: is)?|pata)\s*[:=-]?\s*",
        "",
        line,
        flags=re.IGNORECASE,
    )
    parts = re.split(
        r"(?:[,;]\s*|\s+|^)(?:near(?:by)?|landmark)\s*[:=-]?\s+",
        line,
        maxsplit=1,
        flags=re.IGNORECASE,
    )
    if len(parts) == 2:
        line, landmark = parts
        fields["landmark"] = landmark.strip(" ,.")
    else:
        m = re.search(r"(?:^|,\s*)([^,]+?)\s+(?:ke paas|के पास|அருகில்)$", line, re.IGNORECASE)
        if m:
            fields["landmark"] = m[1].strip()
            line = line[: m.start()]
    if re.search(r"[0-9]", line) and not re.search(r"\d{7}", line):
        fields["line1"] = line.strip(" ,.")
    if any(
        len(v) > 180 or re.search(r"https?://|<|>|@|\d{9}", v, re.IGNORECASE)
        for v in fields.values()
    ):
        return Plan("review")
    if not re.fullmatch("[1-9][0-9]{5}", fields.get("pincode", "")):
        fields.pop("pincode", None)
        return Plan("pin", fields)
    if not fields.get("line1"):
        return Plan("ADDRESS_ISSUE", fields)
    if not fields.get("landmark"):
        return Plan("landmark", fields)
    if not fields.get("city"):
        return Plan("city", fields)
    return Plan("address", fields)


def interpret(raw, now, prior, *, menu=False, waiting=False):
    v = normal(raw)
    if is_stop(raw):
        return Plan("opt-out")
    if v in YES and not raw.strip().endswith("?"):
        return Plan("yes")
    if v in NO:
        return Plan("no")
    if menu and v in CHOICES:
        v = CHOICES[v]
    if re.search(
        r"\b(refunds?|discount|coupon|free delivery|cashback|chhoot|chhut)\b|छूट|रिफंड|रिफ़ंड|தள்ளுபடி|பணத்தைத் திருப்பி",
        v,
    ):
        return Plan("no_promise")
    if re.search(UNTRUSTED, v):
        return Plan("redirect")
    if re.search(r"\b(human|operator|support|agent|representative|madad)\b|सहायता|इंसान|உதவி", v):
        return Plan("handoff")
    if re.search(
        r"idiot|useless|pagal|stupid|go to hell|be+ka+a?r|shut up|बेवकूफ|बेकार|பயனற்ற|முட்டாள்", v
    ):
        return Plan("close_politely")
    if re.search(
        r"\b(cricket|weather|match|joke|score|recommend|phone batao|movie|news)\b|मैच|मेच|மேட்ச்|வானிலை",
        v,
    ):
        return Plan("redirect")
    if re.search(
        r"\b(do not|don't|never|not|no) (?:want to )?(?:return|cancel|reschedule|pay|deliver|send|book|come|change|tomorrow|morning|evening|afternoon)|\bcancel (?:the |my )?(?:slot|reschedule|change)|वापस मत|रद्द मत|ரத்து செய்ய வேண்டாம்",
        v,
    ):
        return Plan("menu")
    rto = bool(re.search(r"\b(return|cancel|wapas|vaapas)\b|वापस|रद्द|திருப்பி அனுப்பு|ரத்து", v))
    pay = bool(re.search(r"\b(online|prepaid|upi|payment link)\b|ऑनलाइन|ஆன்லை", v))
    slots = [name for name, p in SLOTS.items() if re.search(p, v)]
    try:
        day = extract_day(v, now)
    except ValueError:
        return Plan("invalid_day")
    if sum((rto, pay, bool(day or slots))) > 1 or len(slots) > 1:
        return Plan("menu")
    if rto and (
        raw.rstrip().endswith("?") or re.search(r"\b(if|why|what|how|maybe|unless|policy)\b", v)
    ):
        return Plan("CUSTOMER_REFUSED")
    if rto:
        return Plan("rto", {"reason": "Customer confirmed return"})
    if pay:
        return Plan("payment-mode", {"mode": "prepaid"})
    if day or slots or v == "slot":
        if waiting and re.match(r"^(yes|haan|हाँ|ஆம்)[, ]", v) and not day:
            return Plan("day", {"slot": slots[0]} if slots else {})
        if re.search(r"\b\d{1,2}(?::\d\d)?\s*(?:am|pm)\b", v):
            return Plan("slot", {"date": day.isoformat()} if day else {})
        fields = {k: prior[k] for k in ("date", "slot") if k in prior}
        if day:
            fields["date"] = day.isoformat()
        if slots:
            fields["slot"] = slots[0]
        if "date" not in fields:
            return Plan("day", fields)
        target = date.fromisoformat(fields["date"])
        if not now <= target <= now + timedelta(days=3) or target.weekday() == 6:
            return Plan("invalid_day")
        if "slot" not in fields:
            return Plan("slot", fields)
        return Plan("reattempt", dict(fields, note="Customer confirmed"))
    if (
        re.search(ADDRESS, v)
        or re.search(r"(?<!\d)\d{5,6}(?!\d)|^city\b|^near |^\d{1,4}[ ,/-]+[a-z]", v)
        or ("pincode" in prior and not prior.get("line1") and re.search(r"\d", v))
    ):
        return address(raw, prior)
    if re.search(r"didn.t order|never ordered|not ordered|नहीं चाहिए|nahi chahiye|வேண்டாம்", v):
        return Plan("CUSTOMER_REFUSED")
    return Plan("unknown")
