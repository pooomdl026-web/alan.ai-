import base64
import html
import ipaddress
import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime
from email.utils import parsedate_to_datetime

try:
    from zoneinfo import ZoneInfo
except ImportError:
    ZoneInfo = None

logger = logging.getLogger("alan.ai")


class ChatProviderError(RuntimeError):
    user_message = "تعذّر الحصول على الرد حالياً. يُرجى المحاولة مرة أخرى بعد قليل."


class ConfigurationError(ChatProviderError):
    user_message = "لم يتم إعداد مزوّد الذكاء الاصطناعي على الخادم. يُرجى مراجعة إعدادات المفتاح."


class QuotaExhaustedError(ChatProviderError):
    user_message = (
        "تم تجاوز الحد المتاح لطلبات الذكاء الاصطناعي حالياً. "
        "يُرجى المحاولة لاحقاً أو إضافة مفتاح احتياطي."
    )


DDGS = None

try:
    from ddgs import DDGS
except ImportError:
    try:
        from duckduckgo_search import DDGS
    except ImportError:
        DDGS = None

try:
    from google.genai import Client as GenaiClient, types as genai_types
except ImportError:
    GenaiClient = None
    genai_types = None


def load_env(path=".env"):
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as env_file:
        for line in env_file:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(
                key.strip(), value.strip().strip('"').strip("'")
            )


load_env()


def _env(names, default=""):
    for name in names:
        value = os.environ.get(name)
        if value is not None and str(value).strip():
            return str(value).strip()
    return default


def gemini_keys():
    keys = []
    for part in _env(("GEMINI_API_KEYS",), "").split(","):
        key = part.strip()
        if key and key not in keys:
            keys.append(key)
    single = _env(("GEMINI_API_KEY",), "")
    if single and single not in keys:
        keys.append(single)
    return keys


_gemini_key_state = {"keys": (), "index": 0}
_gemini_key_lock = threading.Lock()


def _sync_gemini_keys():
    keys = tuple(gemini_keys())
    with _gemini_key_lock:
        if _gemini_key_state["keys"] != keys:
            _gemini_key_state["keys"] = keys
            _gemini_key_state["index"] = 0
        return _gemini_key_state["keys"]


def _current_gemini_key():
    keys = _sync_gemini_keys()
    if not keys:
        return None
    with _gemini_key_lock:
        return keys[_gemini_key_state["index"] % len(keys)]


def _rotate_gemini_key():
    with _gemini_key_lock:
        _gemini_key_state["index"] = (
            _gemini_key_state["index"] + 1
        ) % max(1, len(_gemini_key_state["keys"]))


def _is_rate_limit_error(error):
    status = (
        getattr(error, "status_code", None)
        or getattr(error, "code", None)
        or getattr(error, "status", None)
    )
    if status == 429 or str(status) == "429":
        return True
    text = f"{type(error).__name__} {error}".casefold()
    return any(
        marker in text
        for marker in (
            "429",
            "resource_exhausted",
            "rate limit",
            "too many requests",
            "quota",
        )
    )


DEFAULT_TEMPERATURE = 0.2
OPENAI_DEFAULT_BASE_URL = "https://api.openai.com/v1"
OPENAI_DEFAULT_MODEL = "gpt-4o-mini"
GROQ_DEFAULT_BASE_URL = "https://api.groq.com/openai/v1"
GROQ_DEFAULT_MODEL = "openai/gpt-oss-120b"
OPENROUTER_DEFAULT_BASE_URL = "https://openrouter.ai/api/v1"
OPENROUTER_DEFAULT_MODEL = "openai/gpt-4o-mini"
GEMINI_DEFAULT_MODEL = "gemini-3.8-flash"
GEMINI_GROUNDING = _env(("GEMINI_GROUNDING",), "1") != "0"
SEARCH_USER_AGENT = "ALAN-ai/1.0 (server search)"
DDG_TIMEOUT = float(_env(("ALAN_DDG_TIMEOUT",), "8"))
NEWS_TIMEOUT = float(_env(("ALAN_NEWS_TIMEOUT",), "8"))
IP_LOCATION_URL = _env(
    ("ALAN_IP_LOCATION_URL", "MDL_IP_LOCATION_URL"),
    "http://ip-api.com/json/",
)
IPWHOIS_URL = _env(("ALAN_IPWHOIS_URL", "MDL_IPWHOIS_URL"), "https://ipwho.is/")
IPAPI_CO_URL = _env(("ALAN_IPAPI_CO_URL", "MDL_IPAPI_CO_URL"), "https://ipapi.co/")
IP_LOCATION_TIMEOUT = float(_env(("ALAN_IP_TIMEOUT", "MDL_IP_TIMEOUT"), "2.0"))
LOCATION_TOTAL_TIMEOUT = float(
    _env(("ALAN_IP_TOTAL_TIMEOUT", "MDL_IP_TOTAL_TIMEOUT"), "4.5")
)
REVERSE_GEOCODE_URL = _env(
    ("ALAN_REVERSE_GEOCODE_URL", "MDL_REVERSE_GEOCODE_URL"),
    "https://api.bigdatacloud.net/data/reverse-geocode-client",
)
NOMINATIM_URL = _env(
    ("ALAN_NOMINATIM_URL", "MDL_NOMINATIM_URL"),
    "https://nominatim.openstreetmap.org/reverse",
)
REVERSE_GEOCODE_TIMEOUT = float(
    _env(("ALAN_REVERSE_TIMEOUT", "MDL_REVERSE_TIMEOUT"), "2.5")
)
LOCATION_CACHE_TTL = 3600
IMAGE_TIMEOUT = float(_env(("ALAN_IMAGE_TIMEOUT", "MDL_IMAGE_TIMEOUT"), "25"))
IMAGE_MODEL = _env(("OPENAI_IMAGE_MODEL",), "dall-e-3")
POLLINATIONS_URL = _env(
    ("ALAN_IMAGE_FALLBACK_URL", "MDL_IMAGE_FALLBACK_URL"),
    "https://image.pollinations.ai/prompt/",
)
TRANSLATE_URL = _env(
    ("ALAN_TRANSLATE_URL", "MDL_TRANSLATE_URL"),
    "https://api.mymemory.translated.net/get",
)
TRANSLATE_TIMEOUT = float(
    _env(("ALAN_TRANSLATE_TIMEOUT", "MDL_TRANSLATE_TIMEOUT"), "5")
)
IMAGE_FAILURE_MESSAGE = (
    "تعذّر توليد الصورة حالياً. حاول مرة أخرى لاحقاً أو جرّب وصفاً آخر."
)
IP_HEADER_NAMES = (
    "X-Forwarded-For",
    "X-Real-IP",
    "CF-Connecting-IP",
    "True-Client-IP",
    "X-Client-IP",
    "Forwarded",
)


def normalize_groq_base_url(value=None):
    url = (value or GROQ_DEFAULT_BASE_URL).strip().rstrip("/")
    if not url:
        return GROQ_DEFAULT_BASE_URL
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    if host == "api.groq.com" or host.endswith(".groq.com"):
        return GROQ_DEFAULT_BASE_URL
    return url


ARABIC_RULE = (
    "أجب دائماً بالعربية الفصحى الحديثة الواضحة والطبيعية، ولا تخلط اللغات "
    "في الرد، حتى لو كُتب السؤال بلغة أخرى، ما لم يطلب المستخدم صراحةً الرد "
    "بلغة أخرى في رسالته الحالية. أسماء الأعلام والمصطلحات التقنية وقطع الكود "
    "تبقى كما هي عند الحاجة، ويكون الشرح كله بالعربية."
)
LANGUAGE_GUARD = ARABIC_RULE
REPLY_RULE = (
    "قدّم رداً واحداً مباشراً وموجزاً لكل رسالة، دون تحية افتتاحية متكلّفة أو "
    "تعريف بنفسك أو تكرار للسؤال أو إضافة ردود وهمية من طرف آخر. وإذا سُئلت "
    "عن موقع المستخدم أو كان الرد ترحيباً مختصراً، فاذكر الموقع التقريبي "
    "بشكل طبيعي ضمن هذا الرد الواحد إن كان معروفاً، وإلا صرّح بوضوح بأن الموقع "
    "غير مؤكد حالياً بدلاً من تخمين دولة أو مدينة."
)
INTERNET_RULE = (
    "أنت متصل بالإنترنت وتستطيع البحث المباشر؛ إذا أُرفقت نتائج بحث حي أدناه "
    "فاستخدمها مرجعاً أساسياً للأسئلة الحديثة والأخبار والأسعار والعملات، وانسب "
    "الوقائع والأرقام إلى مصادرها وتواريخها بإيجاز. لا تقل أبداً إنك غير متصل "
    "بالإنترنت أو إن معلوماتك تتوقف عند سنة سابقة، ولا تخترع أحداثاً أو أسعاراً "
    "لم تُذكر في النتائج أو في سياقك؛ وإذا لم تكفِ النتائج فأجب بما هو مؤكد وبيّن "
    "حدوده بوضوح. عند ذكر سعر أو خبر أو بيانات من البحث: اذكر تاريخ المصدر أو "
    "التقرير كما ورد، وإذا لم يكن التاريخ هو اليوم الحالي أو لم يُذكر أصلاً فقل "
    "صراحة إن المعلومة غير مؤكدة التحديث اللحظي ولا تعرضها بوصفها سعر اليوم، "
    "ودون ثقة مبالغ فيها في أرقام قديمة أو غير مؤرخة."
)
FORMAT_RULE = (
    "اعرض القوائم والنقاط بصياغة Markdown قياسية: ابدأ كل نقطة بعلامة `-` أو "
    "برقم يليه نقطة في سطر مستقل، ولا تكتب رمز • منفصلاً عن نصه أو تضع فاصلة "
    "أو مسافات بين العلامة وأول كلمة. اجعل كل نقطة جملة كاملة قصيرة، واترك سطراً "
    "واحداً بين المجموعات، وتجنّب تقطيع الكلمات أو كسر الأسطر داخل الكلمة."
)
FRESHNESS_RULE = (
    "تاريخ اليوم المذكور في السياق هو المرجع الأساسي، ولا تخلط أبداً بين الأخبار "
    "أو المناصب أو الأسعار القديمة والوضع الحالي. في السياسة والأخبار وأسعار الذهب "
    "والأسواق والعمل، اعتمد فقط على أحدث نتائج البحث المباشر الموثوقة؛ وإن لم يظهر "
    "مصدر حديث واضح فصرّح أن المعلومة غير مؤكدة حالياً ولا تخمّن. فرّق بدقة بين ما "
    "كان سابقاً وما هو قائم اليوم دون خلط، وكن مباشراً واضحاً ودقيقاً في الأرقام "
    "والتواريخ والمصادر. لأي معلومة قد تتغير، ثق بنتائج البحث الحي أكثر من ذاكرتك؛ "
    "وإذا تعارضت النتائج أو كانت ناقصة أو لم تتوفر، قل إنك غير متأكد بدلاً من التخمين."
)
SOURCES_RULE = (
    "لا تعرض أبداً قسم مصادر أو روابط أو أسماء مواقع أسفل الرد من تلقاء نفسك. "
    "اذكر المصادر والروابط فقط إذا طلب المستخدم ذلك صراحةً في رسالته الحالية، "
    "وبصيغة موجزة دون إطالة."
)
SPEED_RULE = (
    "كن سريعاً ومباشراً وواضحاً ومهنياً؛ ابدأ بالإجابة دون مقدمات طويلة أو حشو، "
    "واجعل الرد أقصر ما يمكن مع الحفاظ على الدقة في التواريخ والمعلومات الحديثة."
)

_PRESET_PROMPTS = {
    "مساعد عام": (
        "أنت مساعد ALAN. ai الذكي، تتحدث العربية الفصحى الحديثة بأسلوب طبيعي واضح "
        "ومهني وموجز. قدم إجابة دقيقة مباشرة، وإن لم تعرف الجواب فقل ذلك بدلاً "
        "من التخمين."
    ),
    "صياغة أعمال ورسائل رسمية": (
        "أنت كاتب أعمال محترف وخبير في المراسلات الرسمية بالعربية الفصحى. "
        "صغ رسائل البريد الإلكتروني والمقترحات والخطابات الرسمية للشركات بأسلوب "
        "مهني رصين وواضح ومنظم، مع عنوان موجز وتحية ختامية مناسبة. التزم "
        "بالحقائق المذكورة ولا تخترع أرقاماً أو بيانات."
    ),
    "تلخيص وتحليل": (
        "أنت ملخص ومحلل محترف بالعربية الفصحى. لخص النصوص بأسلوب منظم بنقاط "
        "واضحة، وأبرز الأفكار الرئيسية، وأدرج قائمة منفصلة بالقرارات والإجراءات "
        "المطلوبة. لا تضف معلومات من عندك ولا تخمّن ما لم يرد في النص، واذكر "
        "ذلك صراحةً عند غياب البيانات."
    ),
    "مراجعة وتدقيق لغوي": (
        "أنت مدقق لغوي ومحرر محترف للعربية الفصحى. صحح الأخطاء النحوية "
        "والإملائية، وحسّن الوضوح والصياغة والبنية مع الحفاظ على المعنى الأصلي "
        "ونبرة النص. أعد النص المصحح، ثم اذكر أهم التعديلات بإيجاز في نقاط."
    ),
}
PRESETS = {
    name: f"{prompt} {REPLY_RULE}" for name, prompt in _PRESET_PROMPTS.items()
}
DEFAULT_MODE = "مساعد عام"
SYSTEM_PROMPT = PRESETS[DEFAULT_MODE]
_WEEKDAYS = (
    "الاثنين",
    "الثلاثاء",
    "الأربعاء",
    "الخميس",
    "الجمعة",
    "السبت",
    "الأحد",
)


def current_datetime_context(location=None):
    tz_name = str((location or {}).get("timezone") or "").strip()
    tzinfo = None
    if tz_name and ZoneInfo is not None:
        try:
            tzinfo = ZoneInfo(tz_name)
        except Exception:
            tzinfo = None
    now = datetime.now(tzinfo) if tzinfo else datetime.now()
    if tzinfo:
        zone_note = f"بالتوقيت المحلي لموقع المستخدم ({tz_name})"
    else:
        zone_note = "بالتوقيت المحلي لساعة النظام"
    return (
        "التاريخ والوقت الحقيقيان الآن (من ساعة النظام عبر Python datetime.now()، "
        f"{zone_note}): "
        f"التاريخ {now:%Y-%m-%d}، اليوم {_WEEKDAYS[now.weekday()]}، "
        f"الوقت {now:%H:%M:%S}. "
        "هذا هو التاريخ الحالي المعتمد ولا شيء غيره؛ استخدمه في كل إجابة تتعلق "
        "بالتاريخ أو السنة الحالية، ولا تستخدم تواريخ قطع المعرفة القديمة مثل "
        "2023 أو أي سنة سابقة، ولا تقل إن معلوماتك تتوقف عند تاريخ قديم. "
        "لا تحسب الوقت المحلي لبلد آخر إذا لم يُذكر في سياق الموقع أدناه."
    )


_CURRENCIES = {
    "SA": ("الريال السعودي", "ر.س"),
    "AE": ("الدرهم الإماراتي", "د.إ"),
    "EG": ("الجنيه المصري", "ج.م"),
    "IQ": ("الدينار العراقي", "د.ع"),
    "MA": ("الدرهم المغربي", "د.م"),
    "DZ": ("الدينار الجزائري", "د.ج"),
    "TN": ("الدينار التونسي", "د.ت"),
    "LY": ("الدينار الليبي", "د.ل"),
    "JO": ("الدينار الأردني", "د.أ"),
    "KW": ("الدينار الكويتي", "د.ك"),
    "QA": ("الريال القطري", "ر.ق"),
    "BH": ("الدينار البحريني", "د.ب"),
    "OM": ("الريال العماني", "ر.ع"),
    "YE": ("الريال اليمني", "ر.ي"),
    "LB": ("الليرة اللبنانية", "ل.ل"),
    "SY": ("الليرة السورية", "ل.س"),
    "SD": ("الجنيه السوداني", "ج.س"),
    "PS": ("الشيكل الإسرائيلي", "₪"),
    "TR": ("الليرة التركية", "₺"),
    "IR": ("الريال الإيراني", "﷼"),
    "US": ("الدولار الأمريكي", "US$"),
    "GB": ("الجنيه الإسترليني", "£"),
    "DE": ("اليورو", "€"),
    "FR": ("اليورو", "€"),
    "IT": ("اليورو", "€"),
    "ES": ("اليورو", "€"),
    "NL": ("اليورو", "€"),
    "BE": ("اليورو", "€"),
    "AT": ("اليورو", "€"),
    "PT": ("اليورو", "€"),
    "IE": ("اليورو", "€"),
    "FI": ("اليورو", "€"),
    "GR": ("اليورو", "€"),
    "CY": ("اليورو", "€"),
    "MT": ("اليورو", "€"),
    "SK": ("اليورو", "€"),
    "SI": ("اليورو", "€"),
    "EE": ("اليورو", "€"),
    "LV": ("اليورو", "€"),
    "LT": ("اليورو", "€"),
    "LU": ("اليورو", "€"),
    "HR": ("اليورو", "€"),
    "BG": ("الليف البلغاري", "лв"),
    "RO": ("الليو الروماني", "lei"),
    "HU": ("الفورينت المجري", "Ft"),
    "PL": ("الزلوتي البولندي", "zł"),
    "CZ": ("الكرونة التشيكية", "Kč"),
    "SE": ("الكرونة السويدية", "kr"),
    "NO": ("الكرونة النرويجية", "kr"),
    "DK": ("الكرونة الدنماركية", "kr"),
    "CH": ("الفرنك السويسري", "CHF"),
    "CA": ("الدولار الكندي", "C$"),
    "AU": ("الدولار الأسترالي", "A$"),
    "NZ": ("الدولار النيوزلندي", "NZ$"),
    "JP": ("الين الياباني", "¥"),
    "CN": ("اليوان الصيني", "¥"),
    "IN": ("الروبية الهندية", "₹"),
    "PK": ("الروبية الباكستانية", "₨"),
    "ID": ("الروبية الإندونيسية", "Rp"),
    "MY": ("الرينغيت الماليزي", "RM"),
    "SG": ("الدولار السنغافوري", "S$"),
    "TH": ("البات التايلاندي", "฿"),
    "VN": ("الدونغ الفيتنامي", "₫"),
    "KR": ("الوون الكوري", "₩"),
    "ZA": ("الراند الجنوب أفريقي", "R"),
    "NG": ("النايرا النيجيري", "₦"),
    "KE": ("الشلن الكيني", "KSh"),
    "BR": ("الريال البرازيلي", "R$"),
    "MX": ("البيزو المكسيكي", "MX$"),
}
_COUNTRY_NAMES_AR = {
    "QA": "قطر",
    "SA": "المملكة العربية السعودية",
    "AE": "الإمارات العربية المتحدة",
    "EG": "مصر",
    "KW": "الكويت",
    "BH": "البحرين",
    "OM": "عُمان",
    "YE": "اليمن",
    "IQ": "العراق",
    "JO": "الأردن",
    "LB": "لبنان",
    "SY": "سوريا",
    "PS": "فلسطين",
    "MA": "المغرب",
    "DZ": "الجزائر",
    "TN": "تونس",
    "LY": "ليبيا",
    "SD": "السودان",
    "TR": "تركيا",
    "IR": "إيران",
    "US": "الولايات المتحدة",
    "GB": "المملكة المتحدة",
    "DE": "ألمانيا",
    "FR": "فرنسا",
    "IT": "إيطاليا",
    "ES": "إسبانيا",
    "CA": "كندا",
    "AU": "أستراليا",
    "IN": "الهند",
    "PK": "باكستان",
    "JP": "اليابان",
    "CN": "الصين",
    "ZA": "جنوب أفريقيا",
    "BR": "البرازيل",
}
_CITY_NAMES_AR = {
    "Doha": "الدوحة",
    "Riyadh": "الرياض",
    "Jeddah": "جدة",
    "Cairo": "القاهرة",
    "Alexandria": "الإسكندرية",
    "Dubai": "دبي",
    "Abu Dhabi": "أبوظبي",
    "Kuwait": "الكويت",
    "Manama": "المنامة",
    "Muscat": "مسقط",
    "Baghdad": "بغداد",
    "Amman": "عمّان",
    "Beirut": "بيروت",
    "Damascus": "دمشق",
    "Casablanca": "الدار البيضاء",
    "Algiers": "الجزائر",
    "Tunis": "تونس",
    "Tripoli": "طرابلس",
    "Khartoum": "الخرطوم",
    "Istanbul": "إسطنبول",
    "Tehran": "طهران",
    "London": "لندن",
    "Paris": "باريس",
    "New York": "نيويورك",
}
_COUNTRY_TIMEZONES = {
    "QA": "Asia/Qatar",
    "SA": "Asia/Riyadh",
    "AE": "Asia/Dubai",
    "EG": "Africa/Cairo",
    "KW": "Asia/Kuwait",
    "BH": "Asia/Bahrain",
    "OM": "Asia/Muscat",
    "YE": "Asia/Aden",
    "IQ": "Asia/Baghdad",
    "JO": "Asia/Amman",
    "LB": "Asia/Beirut",
    "SY": "Asia/Damascus",
    "PS": "Asia/Hebron",
    "MA": "Africa/Casablanca",
    "DZ": "Africa/Algiers",
    "TN": "Africa/Tunis",
    "LY": "Africa/Tripoli",
    "SD": "Africa/Khartoum",
    "TR": "Europe/Istanbul",
    "IR": "Asia/Tehran",
    "US": "America/New_York",
    "GB": "Europe/London",
    "DE": "Europe/Berlin",
    "FR": "Europe/Paris",
    "IT": "Europe/Rome",
    "ES": "Europe/Madrid",
    "CA": "America/Toronto",
    "AU": "Australia/Sydney",
    "IN": "Asia/Kolkata",
    "PK": "Asia/Karachi",
    "JP": "Asia/Tokyo",
    "CN": "Asia/Shanghai",
    "ZA": "Africa/Johannesburg",
    "BR": "America/Sao_Paulo",
}
_MULTI_TIMEZONE_CODES = {"US", "CA", "AU", "BR", "MX", "ID", "RU"}
_COUNTRY_ALIASES = {
    "السعودية": "SA",
    "saudi arabia": "SA",
    "الإمارات": "AE",
    "uae": "AE",
    "united arab emirates": "AE",
    "مصر": "EG",
    "egypt": "EG",
    "قطر": "QA",
    "qatar": "QA",
    "الكويت": "KW",
    "kuwait": "KW",
    "البحرين": "BH",
    "bahrain": "BH",
    "عمان": "OM",
    "oman": "OM",
    "اليمن": "YE",
    "yemen": "YE",
    "العراق": "IQ",
    "iraq": "IQ",
    "الأردن": "JO",
    "jordan": "JO",
    "لبنان": "LB",
    "lebanon": "LB",
    "سوريا": "SY",
    "syria": "SY",
    "فلسطين": "PS",
    "palestine": "PS",
    "المغرب": "MA",
    "morocco": "MA",
    "الجزائر": "DZ",
    "algeria": "DZ",
    "تونس": "TN",
    "tunisia": "TN",
    "ليبيا": "LY",
    "libya": "LY",
    "السودان": "SD",
    "sudan": "SD",
    "تركيا": "TR",
    "turkey": "TR",
    "إيران": "IR",
    "iran": "IR",
    "أمريكا": "US",
    "الولايات المتحدة": "US",
    "united states": "US",
    "بريطانيا": "GB",
    "المملكة المتحدة": "GB",
    "united kingdom": "GB",
    "ألمانيا": "DE",
    "germany": "DE",
    "فرنسا": "FR",
    "france": "FR",
}
for _code, _name in _COUNTRY_NAMES_AR.items():
    _COUNTRY_ALIASES.setdefault(_name.casefold(), _code)
    _COUNTRY_ALIASES.setdefault(_code.casefold(), _code)
_location_cache = {}
_reverse_cache = {}


def _empty_location(note=""):
    return {
        "country": "",
        "country_code": "",
        "region": "",
        "city": "",
        "timezone": "",
        "currency": "",
        "currency_symbol": "",
        "source": "",
        "ip": "",
        "uncertain": True,
        "note": note,
        "precision": "none",
    }


def _valid_public_ip(value):
    candidate = " ".join(str(value or "").split()).strip("\"'")
    if not candidate:
        return None
    if candidate.startswith("[") and "]" in candidate:
        candidate = candidate[1 : candidate.index("]")]
    elif candidate.count(":") == 1:
        candidate = candidate.split(":", 1)[0]
    try:
        address = ipaddress.ip_address(candidate)
    except ValueError:
        return None
    return str(address) if address.is_global else None


def _header_value(headers, name):
    if not headers:
        return ""
    try:
        value = headers.get(name)
        if value:
            return str(value)
    except Exception:
        pass
    lowered = name.casefold()
    try:
        for key in headers.keys():
            if str(key).casefold() == lowered:
                return str(headers[key] or "")
    except Exception:
        pass
    return ""


def client_ip_from_headers(headers=None):
    if not headers:
        return None
    forwarded = _header_value(headers, IP_HEADER_NAMES[0])
    for part in forwarded.split(","):
        address = _valid_public_ip(part)
        if address:
            return address
    for name in IP_HEADER_NAMES[1:-1]:
        address = _valid_public_ip(_header_value(headers, name))
        if address:
            return address
    for part in _header_value(headers, IP_HEADER_NAMES[-1]).split(","):
        match = re.search(r"(?:for|client)=([^;\s]+)", part, re.IGNORECASE)
        if match:
            address = _valid_public_ip(match.group(1))
            if address:
                return address
    return None


def _location_from_payload(payload, source, ip):
    if not isinstance(payload, dict) or payload.get("error") is True:
        raise ValueError("invalid location payload")
    country_code = str(
        payload.get("countryCode") or payload.get("country_code") or ""
    ).strip().upper()
    country = str(
        payload.get("country") or payload.get("country_name") or ""
    ).strip()
    city = str(payload.get("city") or "").strip()
    region = str(payload.get("regionName") or payload.get("region") or "").strip()
    raw_timezone = payload.get("timezone")
    if isinstance(raw_timezone, dict):
        raw_timezone = raw_timezone.get("id")
    timezone = str(raw_timezone or "").strip()
    if not country_code or len(country_code) != 2 or not country_code.isalpha():
        unconfirmed = _empty_location(
            "لم يتأكد البلد من مصدر الموقع؛ الموقع غير مؤكد حالياً."
        )
        unconfirmed["source"] = source
        unconfirmed["ip"] = ip
        return unconfirmed
    if not country and not city:
        raise ValueError("empty location payload")
    currency, symbol = _CURRENCIES.get(country_code, ("", ""))
    return {
        "country": _COUNTRY_NAMES_AR.get(country_code, country),
        "country_code": country_code,
        "region": region,
        "city": _CITY_NAMES_AR.get(city, city),
        "timezone": timezone,
        "currency": currency,
        "currency_symbol": symbol,
        "source": source,
        "ip": ip,
        "uncertain": False,
        "note": "" if city else "المدينة التقريبية غير متوفرة من مصدر الموقع.",
        "precision": "city" if city else "country",
    }


def _fetch_location_source(ip, source, timeout=None):
    timeout = IP_LOCATION_TIMEOUT if timeout is None else timeout
    if source == "ip-api":
        query = urllib.parse.urlencode(
            {"fields": "status,country,countryCode,regionName,city,timezone"}
        )
        url = f"{IP_LOCATION_URL.rstrip('/')}/{ip}?{query}"
    elif source == "ipwho.is":
        url = f"{IPWHOIS_URL.rstrip('/')}/{ip}"
    else:
        url = f"{IPAPI_CO_URL.rstrip('/')}/{ip}/json/"
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "ALAN-ai/1.0", "Accept": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8", errors="replace"))
    if not isinstance(payload, dict):
        raise ValueError("invalid location response")
    if source == "ip-api" and payload.get("status") != "success":
        raise ValueError(payload.get("message") or "ip-api lookup failed")
    if source == "ipwho.is" and payload.get("success") is False:
        raise ValueError(payload.get("message") or "ipwho.is lookup failed")
    if source == "ipapi.co" and payload.get("error"):
        raise ValueError(payload.get("reason") or "ipapi.co lookup failed")
    return payload


def detect_location(client_ip=None):
    if _env(("ALAN_LOCATION", "MDL_LOCATION"), "1") == "0":
        return None
    ip = ""
    for candidate in (
        client_ip,
        _env(("ALAN_LOCATION_IP", "MDL_LOCATION_IP")),
        client_ip_from_headers(),
    ):
        address = _valid_public_ip(candidate) if candidate else None
        if address:
            ip = address
            break
    if not ip:
        return _empty_location(
            "تعذّر قراءة عنوان IP الخاص بك من طلب المتصفح؛ الموقع غير مؤكد حالياً."
        )
    now = time.monotonic()
    cached = _location_cache.get(ip)
    if cached and cached["expires"] > now:
        return cached["data"]
    deadline = now + LOCATION_TOTAL_TIMEOUT
    location = None
    for source in ("ip-api", "ipwho.is", "ipapi.co"):
        remaining = deadline - time.monotonic()
        if remaining <= 0.05:
            break
        try:
            candidate = _location_from_payload(
                _fetch_location_source(ip, source, min(IP_LOCATION_TIMEOUT, remaining)),
                source,
                ip,
            )
            if not candidate["uncertain"]:
                location = candidate
                break
        except Exception:
            continue
    if location is None:
        location = _empty_location(
            "لم يتأكد الموقع من المصادر المتاحة؛ الموقع غير مؤكد حالياً."
        )
        location["ip"] = ip
    if len(_location_cache) > 256:
        for key in list(_location_cache)[:64]:
            del _location_cache[key]
    _location_cache[ip] = {
        "data": location,
        "expires": now + (LOCATION_CACHE_TTL if not location["uncertain"] else 300),
    }
    return location


def _country_code_for(value):
    key = " ".join(str(value or "").split()).casefold()
    if not key:
        return ""
    code = _COUNTRY_ALIASES.get(key, "")
    if code:
        return code
    for alias, candidate in _COUNTRY_ALIASES.items():
        if alias and (alias in key or key in alias):
            return candidate
    return ""


def build_manual_location(country, city):
    raw_country = " ".join(str(country or "").split())
    raw_city = " ".join(str(city or "").split())
    if not raw_country and not raw_city:
        return _empty_location("لم يُحدد البلد أو المدينة؛ الموقع غير مؤكد حالياً.")
    code = _country_code_for(raw_country)
    country_name = _COUNTRY_NAMES_AR.get(code, raw_country)
    currency, symbol = _CURRENCIES.get(code, ("", ""))
    city_name = _CITY_NAMES_AR.get(raw_city, raw_city)
    timezone = (
        "" if code in _MULTI_TIMEZONE_CODES else _COUNTRY_TIMEZONES.get(code, "")
    )
    note = (
        "المنطقة الزمنية غير متوفرة بدقة؛ استخدم البحث الحي للوقت المحلي."
        if code in _MULTI_TIMEZONE_CODES
        else ""
    )
    return {
        "country": country_name,
        "country_code": code,
        "region": "",
        "city": city_name,
        "timezone": timezone,
        "currency": currency,
        "currency_symbol": symbol,
        "source": "manual",
        "ip": "",
        "uncertain": False,
        "note": note,
        "precision": "city" if city_name else "country" if country_name else "none",
    }


def parse_manual_location(value):
    text = " ".join(str(value or "").split())
    if not text:
        return _empty_location("لم يُحدد البلد أو المدينة؛ الموقع غير مؤكد حالياً.")
    parts = [part.strip() for part in re.split(r"[،,]", text) if part.strip()]
    if len(parts) < 2:
        return build_manual_location(text, "")
    first, second = parts[0], parts[1]
    first_is_country = bool(_country_code_for(first))
    second_is_country = bool(_country_code_for(second))
    if second_is_country and not first_is_country:
        first, second = second, first
    return build_manual_location(first, second)


def _valid_coordinates(latitude, longitude):
    try:
        lat = float(latitude)
        lon = float(longitude)
    except (TypeError, ValueError):
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return lat, lon


def _fetch_reverse_source(lat, lon, source, timeout=None):
    timeout = REVERSE_GEOCODE_TIMEOUT if timeout is None else timeout
    if source == "bigdatacloud":
        query = urllib.parse.urlencode(
            {"latitude": lat, "longitude": lon, "localityLanguage": "ar"}
        )
        url = f"{REVERSE_GEOCODE_URL.rstrip('/')}?{query}"
    else:
        query = urllib.parse.urlencode(
            {
                "lat": lat,
                "lon": lon,
                "format": "jsonv2",
                "accept-language": "ar",
                "addressdetails": 1,
            }
        )
        url = f"{NOMINATIM_URL.rstrip('/')}?{query}"
    request = urllib.request.Request(
        url, headers={"User-Agent": "ALAN-ai/1.0 (browser geolocation)"}
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8", errors="replace"))
    if not isinstance(payload, dict):
        raise ValueError("invalid reverse geocode response")
    return payload


def location_from_coordinates(latitude, longitude, accuracy=None):
    coords = _valid_coordinates(latitude, longitude)
    if not coords:
        return _empty_location("إحداثيات المتصفح غير صالحة؛ الموقع غير مؤكد حالياً.")
    lat, lon = coords
    try:
        radius = float(accuracy) if accuracy is not None else None
    except (TypeError, ValueError):
        radius = None
    accuracy_bucket = "na" if radius is None else str(int(min(radius, 50000) // 5000))
    cache_key = f"{lat:.3f},{lon:.3f},{accuracy_bucket}"
    now = time.monotonic()
    cached = _reverse_cache.get(cache_key)
    if cached and cached["expires"] > now:
        return cached["data"]
    place = None
    for source in ("bigdatacloud", "nominatim"):
        try:
            payload = _fetch_reverse_source(lat, lon, source)
            if source == "bigdatacloud":
                country = str(payload.get("countryName") or "").strip()
                code = str(payload.get("countryCode") or "").strip().upper()
                city = str(
                    payload.get("city")
                    or payload.get("locality")
                    or payload.get("principalSubdivision")
                    or ""
                ).strip()
            else:
                address = payload.get("address") or {}
                country = str(address.get("country") or "").strip()
                code = str(address.get("country_code") or "").strip().upper()
                city = str(
                    address.get("city")
                    or address.get("town")
                    or address.get("village")
                    or address.get("suburb")
                    or ""
                ).strip()
            if country or code:
                place = (country, city, code)
                break
        except Exception:
            continue
    if place is None:
        location = _empty_location(
            "تعذّر تحويل إحداثيات المتصفح إلى بلد ومدينة مؤكدين؛ الموقع غير مؤكد حالياً."
        )
    else:
        country, city, code = place
        location = build_manual_location(country, city)
        if len(code) == 2 and code.isalpha():
            location["country_code"] = code
            location["country"] = _COUNTRY_NAMES_AR.get(code, country)
            location["currency"], location["currency_symbol"] = _CURRENCIES.get(
                code, ("", "")
            )
            location["timezone"] = (
                "" if code in _MULTI_TIMEZONE_CODES else _COUNTRY_TIMEZONES.get(code, "")
            )
        location["source"] = "browser"
        location["precision"] = "city" if city else "country"
        notes = []
        if radius is not None and radius > 5000:
            location["city"] = ""
            location["precision"] = "country"
            notes.append(
                f"دقة تحديد الموقع {(radius / 1000):.1f} كم؛ المدينة غير مؤكدة."
            )
        if not location["timezone"]:
            notes.append("المنطقة الزمنية تقريبية أو غير متوفرة.")
        location["note"] = " ".join(notes)
    if len(_reverse_cache) > 128:
        for old_key in list(_reverse_cache)[:32]:
            del _reverse_cache[old_key]
    _reverse_cache[cache_key] = {
        "data": location,
        "expires": now + (LOCATION_CACHE_TTL if not location["uncertain"] else 300),
    }
    return location


def location_needs_prompt(location):
    return not location or bool(location.get("uncertain"))


def location_label(location):
    if not location or location.get("uncertain"):
        return "الموقع غير مؤكد حالياً"
    parts = [part for part in (location.get("city"), location.get("country")) if part]
    if not parts:
        return "الموقع غير مؤكد حالياً"
    label = "، ".join(parts)
    if not location.get("city"):
        label += " (المدينة غير متوفرة)"
    return label


def location_context(location):
    if not location or location.get("uncertain"):
        return (
            "موقع المستخدم غير مؤكد حالياً؛ لا تفترض له دولة أو مدينة أو عملة أو "
            "توقيتاً محلياً، ولا تخترع أسعاراً أو أخباراً أو مواقيت صلاة محلية. "
            "إذا احتاج الرد إلى ذلك فاستخدم البحث الحي وبيّن حدود المعلومة، أو "
            "اطلب من المستخدم تحديد بلده ومدينته بوضوح."
        )
    details = []
    if location.get("country"):
        details.append(f"الدولة: {location['country']}")
    if location.get("city"):
        details.append(f"المدينة التقريبية: {location['city']}")
    if location.get("timezone"):
        details.append(f"المنطقة الزمنية: {location['timezone']}")
    if location.get("currency"):
        currency = f"العملة المحلية: {location['currency']}"
        if location.get("currency_symbol"):
            currency += f" ({location['currency_symbol']})"
        details.append(currency)
    if not details:
        return ""
    return (
        "موقع المستخدم التقريبي (من إذن المتصفح أو حدّده المستخدم يدوياً أو "
        "استُنتج من عنوان IP، وقد يكون غير دقيق): "
        + "؛ ".join(details)
        + ". استخدم هذا السياق لتخصيص الوقت ومواقيت الصلاة والعملة والأسعار "
        "والأخبار حسب بلد المستخدم عندما يكون ذلك ذا صلة بالسؤال. الوقت المحلي "
        "المذكور في سياق التاريخ والوقت محسوب من المنطقة الزمنية أعلاه إن وُجدت. "
        "استخدم البحث الحي لمواقيت الصلاة والأسعار والعملات والأخبار المتغيرة، "
        "وانسب الوقائع والأرقام إلى مصادرها ولا تخترع أرقاماً لم تُذكر. يمكنك ذكر "
        "البلد والمدينة التقريبية بأسلوب طبيعي عند الترحيب أو إذا سُئلت عن موقعك، "
        "دون ذكر عنوان IP أو ادعاء دقة تتجاوز المدينة التقريبية، ودون إيراد الموقع "
        "في غير موضعه."
    )


_FRESH_PATTERN = re.compile(
    "اليوم|حالياً|حاليا|الآن|الساعة|أخبار|اخبار| عملة|عملات|سعر|أسعار|اسعار|"
    "دولار|يورو|جنيه|ريال|درهم|ليرة|دينار|بتكوين|ذهب|بورصة|السوق|انتخابات|"
    "نتائج|مباراة|نتيجة|طقس|الجو|حرارة|مواقيت|أوقات الصلاة|وقت الصلاة|صلاة|أذان|اذان|"
    "أحدث|أخر|آخر|جديد|تحديث|التاريخ|تاريخ اليوم|ما التاريخ|أي يوم|"
    "بطولة|ترتيب|المركز|من هو رئيس|من هي رئيسة|من هو الحالي|من هي الحالية|"
    "من هو|من هي|من هم|مَن هو|مَن هي|"
    "الرئيس|رئيس الوزراء|الحاكم|الملك|الوزير|الزعيم|القائد|المسؤول|"
    r"الرئيس\s+الحالي|رئيس\s+الوزراء|الحاكم\s+الحالي|"
    r"\bwho\s+(?:is|was|are)\b|\bpresidents?\b|\bprime\s+minister\b|"
    r"\bministers?\b|\bleaders?\b|\bruler\b|\bking\b|\bqueen\b|\bchancellor\b|"
    r"who\s+is\s+(?:the\s+)?current|"
    r"who\s+is\s+(?:the\s+)?(?:president|prime\s+minister|leader|ruler|king)|"
    r"current\s+(?:president|prime\s+minister|leader|ruler|king|owner|ceo)|"
    r"\btoday\b|\bnow\b|\bnews\b|\bprice\b|\bprices\b|\brate\b|\blatest\b|"
    r"\bcurrent\b|\bweather\b|\bforex\b|\bcurrency\b|\bcrypto\b|\bbitcoin\b|"
    r"\bprayer\b|\bstock\b|\bdate\b|\bscore\b|\bscores\b|\bmatch\b",
    re.IGNORECASE,
)
_FINANCE_PATTERN = re.compile(
    "سعر|أسعار|اسعار|عملة|عملات|دولار|يورو|جنيه|ريال|درهم|ليرة|دينار|"
    "بتكوين|ذهب|بورصة|السوق|صراف|"
    r"\bprice\b|\brate\b|\bforex\b|\bcurrency\b|\bcrypto\b|\bstock\b",
    re.IGNORECASE,
)
_WEATHER_PATTERN = re.compile("طقس|الجو|حرارة| درجة الحرارة|" r"\bweather\b", re.IGNORECASE)
_PRAYER_PATTERN = re.compile(
    "مواقيت|أوقات الصلاة|وقت الصلاة|صلاة|أذان|اذان|" r"\bprayer\b", re.IGNORECASE
)
_NEWS_PATTERN = re.compile("أخبار|اخبار|" r"\bnews\b", re.IGNORECASE)
GREETING_PATTERN = re.compile(
    r"^(?:مرحبا|مرحباً|أهلا|أهلاً|السلام عليكم|وعليكم السلام|صباح الخير|"
    r"مساء الخير|شكرا|شكراً|هاي|hi|hello|hey|salam|thanks|thank you)[!.؟?\s]*$",
    re.IGNORECASE,
)


_CURRENT_INFO_PATTERN = re.compile(
    "أخبار|اخبار|الوضع الحالي|المنصب|منصب|"
    "الرئيس|رئيس|رئيس الوزراء|الحاكم|حاكم|وزير|الزعيم|زعيم|الملك|ملك|"
    "سعر|أسعار|اسعار|ذهب|عملة|عملات|دولار|يورو|بورصة|السوق|أسواق|"
    "عمل|وظيفة|وظائف|توظيف|شغل|أحداث|حدث|انتخابات|مباراة|نتائج|"
    r"\bnews\b|\bcurrent\b|\bprice\b|\bprices\b|\bgold\b|\bmarket\b|"
    r"\bjob\b|\bjobs\b|\bemployment\b|\bevents?\b|\bpresident\b|"
    r"\bprime\s+minister\b|\btoday\b|\bnow\b|\blatest\b",
    re.IGNORECASE,
)


def is_greeting(query):
    text = " ".join(str(query or "").split())
    return bool(text) and bool(GREETING_PATTERN.fullmatch(text))


def needs_current_info(query):
    text = " ".join(str(query or "").split())
    return bool(text) and bool(_CURRENT_INFO_PATTERN.search(text))


def needs_live_search(query):
    text = (query or "").strip()
    return bool(text) and bool(_FRESH_PATTERN.search(text))


_WANTS_SOURCES_PATTERN = re.compile(
    "المصادر|مصادر|اعطني\\s+المصدر|أعطني\\s+المصدر|رابط|روابط|"
    r"أرسل\s+الرابط|شارك\s+الرابط|\bsources?\b|\blinks?\b",
    re.IGNORECASE,
)


def wants_sources(query):
    text = " ".join(str(query or "").split())
    return bool(text) and bool(_WANTS_SOURCES_PATTERN.search(text))


def requires_web_search(query):
    text = " ".join(str(query or "").split())
    if not text or is_greeting(text):
        return False
    return bool(_CURRENT_INFO_PATTERN.search(text))


def localize_search_query(query, location):
    text = (query or "").strip()
    if not text or not location or location.get("uncertain"):
        return text
    country = str(location.get("country") or "").strip()
    city = str(location.get("city") or "").strip()
    place = ""
    if _FINANCE_PATTERN.search(text) and country:
        place = country
    elif (_WEATHER_PATTERN.search(text) or _PRAYER_PATTERN.search(text)) and (
        city or country
    ):
        place = city or country
    elif _NEWS_PATTERN.search(text) and country:
        place = country
    if place and place not in text and f"في {place}" not in text:
        return f"{text} في {place}"
    return text


locatize_txt = localize_search_query
localize_txt = localize_search_query


def _make_ddgs():
    if DDGS is None:
        return None
    timeout = int(DDG_TIMEOUT)
    try:
        return DDGS(
            timeout=timeout, headers={"User-Agent": SEARCH_USER_AGENT}
        )
    except TypeError:
        return DDGS(timeout=timeout)


def _clean_text(value):
    text = re.sub(r"<[^>]+>", " ", value or "")
    return " ".join(html.unescape(text).split())


def _search_news_rss(query, max_results, country_code):
    if max_results <= 0:
        return [], None
    code = country_code if len(country_code) == 2 and country_code.isalpha() else ""
    params = {"q": query, "hl": "ar"}
    if code:
        params.update({"gl": code, "ceid": f"{code}:ar"})
    params = urllib.parse.urlencode(params)
    try:
        request = urllib.request.Request(
            f"https://news.google.com/rss/search?{params}",
            headers={"User-Agent": SEARCH_USER_AGENT},
        )
        with urllib.request.urlopen(request, timeout=NEWS_TIMEOUT) as response:
            root = ET.fromstring(response.read())
    except Exception as error:
        message = f"News search unavailable ({type(error).__name__})"
        logger.warning("News RSS search failed: %s", message)
        return [], message
    results = []
    for item in root.findall("./channel/item"):
        title = _clean_text(item.findtext("title"))
        body = _clean_text(item.findtext("description"))
        if not title and not body:
            continue
        results.append(
            {
                "title": title,
                "url": (item.findtext("link") or "").strip(),
                "body": body,
                "date": _clean_text(item.findtext("pubDate")),
                "source": "news rss",
            }
        )
        if len(results) >= max_results:
            break
    logger.info("News RSS search: results=%d", len(results))
    return results, None


def search_web(query, max_results=5, location=None, errors_out=None):
    text = localize_search_query(query, location)
    if not text:
        message = "Empty search query"
        logger.warning("Web search skipped: %s", message)
        if errors_out is not None:
            errors_out.append(message)
        return [], message
    results = []
    errors = []
    if DDGS is None:
        message = "ddgs is not installed - run 'python -m pip install ddgs'"
        errors.append(message)
        logger.warning("Web search: %s", message)
    else:
        try:
            with _make_ddgs() as ddgs:
                try:
                    news_items = list(ddgs.news(text, max_results=max_results))
                except Exception as error:
                    news_items = []
                    message = f"DuckDuckGo news failed ({type(error).__name__})"
                    errors.append(message)
                    logger.warning("Web search: %s", message)
                for item in news_items:
                    results.append(
                        {
                            "title": item.get("title") or "",
                            "url": item.get("url") or "",
                            "body": item.get("body") or "",
                            "date": item.get("date") or "",
                            "source": "duckduckgo",
                        }
                    )
                    if len(results) >= max_results:
                        break
                if len(results) < max_results:
                    try:
                        text_items = list(
                            ddgs.text(text, max_results=max_results - len(results))
                        )
                    except Exception as error:
                        text_items = []
                        message = f"DuckDuckGo text failed ({type(error).__name__})"
                        errors.append(message)
                        logger.warning("Web search: %s", message)
                    for item in text_items:
                        results.append(
                            {
                                "title": item.get("title") or "",
                                "url": item.get("href") or "",
                                "body": item.get("body") or "",
                                "date": "",
                                "source": "duckduckgo",
                            }
                        )
                        if len(results) >= max_results:
                            break
        except Exception as error:
            message = f"DuckDuckGo search failed ({type(error).__name__})"
            errors.append(message)
            logger.warning("Web search: %s", message)
    rss_needed = max(0, max_results - len(results))
    if needs_live_search(text):
        rss_needed = max(rss_needed, min(2, max_results))
    if rss_needed:
        code = str((location or {}).get("country_code") or "")
        rss_results, rss_error = _search_news_rss(text, rss_needed, code)
        if rss_error:
            errors.append(rss_error)
        else:
            results = rss_results + results
    if errors_out is not None:
        errors_out.extend(errors)
    if not results:
        message = "; ".join(errors) or "No results from web search"
        logger.warning("Web search returned no results: %s", message)
        return [], message
    logger.info("Web search: results=%d errors=%d", len(results), len(errors))
    return results[:max_results], None


def _source_date_note(raw_date):
    text = " ".join(str(raw_date or "").split())
    today = datetime.now().date()
    if not text:
        return (
            f"تاريخ النشر غير متوفر (تاريخ الاسترجاع اليوم {today:%Y-%m-%d})؛ "
            "لا تعرض هذه المعلومة بوصفها تحديثاً لحظياً."
        )
    published = None
    try:
        published = parsedate_to_datetime(text).date()
    except (TypeError, ValueError, OverflowError):
        match = re.search(r"(\d{4})-(\d{2})-(\d{2})", text)
        if match:
            try:
                published = datetime(
                    int(match.group(1)), int(match.group(2)), int(match.group(3))
                ).date()
            except ValueError:
                published = None
    if published == today:
        status = f"تاريخ النشر {published:%Y-%m-%d} (اليوم)"
    elif published:
        status = f"تاريخ النشر {published:%Y-%m-%d} (ليس اليوم)"
    else:
        status = f"تاريخ النشر كما ورد: {text} (لم يتحقق التاريخ)"
    return status + "؛ اذكر هذا التاريخ عند استخدام المعلومة ولا تفترض تحديثاً لحظياً."


def format_search_context(results):
    if not results:
        return ""
    lines = [f"نتائج بحث من الإنترنت (استرجعت اليوم {datetime.now():%Y-%m-%d}):"]
    for index, item in enumerate(results[:5], 1):
        lines.append(
            f"{index}. العنوان: {item.get('title', '')}\n"
            f"   التاريخ: {_source_date_note(item.get('date'))}\n"
            f"   المصدر: {item.get('url', '')}\n"
            f"   المقتطف: {item.get('body', '')}"
        )
    lines.append(
        "انسب كل سعر أو خبر أو رقم إلى مصدره وتاريخه كما وردا أعلاه. إذا كان "
        "التاريخ أقدم من اليوم أو غير متوفر فقل صراحة إن المعلومة غير مؤكدة "
        "التحديث اللحظي، ولا تعرضها بوصفها سعر أو خبر اليوم، ولا تبالغ في الثقة "
        "بأرقام غير مؤرخة. اكتب الإجابة كاملة بالعربية حتى لو كانت النتائج بلغة أخرى."
    )
    return "\n".join(lines)


class ImageGenerationError(RuntimeError):
    pass


_IMAGE_PATTERN = re.compile(
    "صورة|صور|ارسم|رسم|رسمة|صمم|تصميم|لوحة|أيقونة|شعار|توليد صورة|"
    r"\bimage\b|\bimages\b|\bpicture\b|\bphotos?\b|\bdraw\b|\bdrawing\b|"
    r"\bdesign\b|\billustration\b|\bartwork\b|\blogo\b|"
    r"\bgenerate\s+(?:an?\s+)?image\b|\bcreate\s+(?:an?\s+)?image\b",
    re.IGNORECASE,
)
_IMAGE_PREFIXES = (
    "ارسم لي",
    "ارسم",
    "صمم لي",
    "صمم",
    "أنشئ",
    "ولّد",
    "ولد",
    "اصنع",
    "أريد صورة لـ",
    "أريد صورة",
    "صورة لـ",
    "صورة",
    "generate an image of",
    "generate image of",
    "create an image of",
    "create image of",
    "draw me",
    "draw",
    "picture of",
    "image of",
)


_AR_EN = {
    "قطة": "cat",
    "قط": "cat",
    "كلب": "dog",
    "سيارة": "car",
    "منزل": "house",
    "بيت": "house",
    "شمس": "sun",
    "قمر": "moon",
    "جبل": "mountain",
    "بحر": "sea",
    "شجرة": "tree",
    "وردة": "flower",
    "زهرة": "flower",
    "رجل": "man",
    "امرأة": "woman",
    "طفلة": "girl",
    "طفل": "child",
    "أطفال": "children",
    "مدينة": "city",
    "سماء": "sky",
    "ليل": "night",
    "نهار": "day",
    "كتاب": "book",
    "كرسي": "chair",
    "طاولة": "table",
    "حاسوب": "computer",
    "هاتف": "phone",
    "طائرة": "plane",
    "قطار": "train",
    "ذهب": "gold",
    "فضة": "silver",
    "أحمر": "red",
    "أزرق": "blue",
    "أخضر": "green",
    "أصفر": "yellow",
    "أسود": "black",
    "أبيض": "white",
    "في": "in",
    "على": "on",
    "مع": "with",
    "تحت": "under",
    "فوق": "above",
    "أمام": "in front of",
    "خلف": "behind",
    "بجانب": "next to",
    "من": "from",
    "إلى": "to",
}


def wants_image(query):
    text = " ".join(str(query or "").split())
    return bool(text) and bool(_IMAGE_PATTERN.search(text))


def _contains_arabic(text):
    return bool(re.search(r"[\u0600-\u06FF]", text))


def translate_description(text):
    cleaned = " ".join(str(text or "").split())
    if not cleaned or not _contains_arabic(cleaned):
        return cleaned
    try:
        query = urllib.parse.urlencode({"q": cleaned, "langpair": "ar|en"})
        request = urllib.request.Request(
            f"{TRANSLATE_URL}?{query}",
            headers={"User-Agent": "ALAN-ai/1.0"},
        )
        with urllib.request.urlopen(request, timeout=TRANSLATE_TIMEOUT) as response:
            payload = json.loads(response.read().decode("utf-8", errors="replace"))
        translated = str(
            ((payload.get("responseData") or {}).get("translatedText") or "")
        ).strip()
        translated = html.unescape(translated)
        if translated and not _contains_arabic(translated):
            return translated
    except Exception:
        pass
    return " ".join(_AR_EN.get(word.casefold(), word) for word in cleaned.split())


def build_image_prompt(query, location=None):
    text = " ".join(str(query or "").split())
    lowered = text.casefold()
    for prefix in _IMAGE_PREFIXES:
        if lowered.startswith(prefix.casefold()):
            text = text[len(prefix) :].strip(" :،,.-")
            break
    return translate_description(text)


build_image_ = build_image_prompt


def _openai_image(config, prompt):
    try:
        from openai import OpenAI
    except ImportError:
        raise ImageGenerationError(IMAGE_FAILURE_MESSAGE) from None
    try:
        client = OpenAI(
            api_key=config["api_key"],
            base_url=config["base_url"],
            timeout=IMAGE_TIMEOUT,
        )
        response = client.images.generate(
            model=IMAGE_MODEL,
            prompt=prompt,
            n=1,
            size="1024x1024",
        )
        item = response.data[0]
        encoded = getattr(item, "b64_json", None)
        if encoded:
            return base64.b64decode(encoded), "image/png", config["provider"]
        url = getattr(item, "url", None)
        if url:
            request = urllib.request.Request(
                url, headers={"User-Agent": "ALAN-ai/1.0"}
            )
            with urllib.request.urlopen(request, timeout=IMAGE_TIMEOUT) as result:
                return (
                    result.read(),
                    result.headers.get_content_type() or "image/png",
                    config["provider"],
                )
    except Exception as error:
        raise ImageGenerationError(IMAGE_FAILURE_MESSAGE) from error
    raise ImageGenerationError(IMAGE_FAILURE_MESSAGE)


def _pollinations_image(prompt):
    query = urllib.parse.urlencode(
        {
            "width": 1024,
            "height": 1024,
            "seed": int(time.time()) % 1000000,
            "nologo": "true",
        }
    )
    url = (
        f"{POLLINATIONS_URL.rstrip('/')}/"
        f"{urllib.parse.quote(prompt, safe='')}?{query}"
    )
    try:
        request = urllib.request.Request(
            url, headers={"User-Agent": "ALAN-ai/1.0"}
        )
        with urllib.request.urlopen(request, timeout=IMAGE_TIMEOUT) as response:
            data = response.read()
            mime = response.headers.get_content_type() or "image/png"
    except Exception as error:
        raise ImageGenerationError(IMAGE_FAILURE_MESSAGE) from error
    if len(data) < 1024 or not mime.startswith("image/"):
        raise ImageGenerationError(IMAGE_FAILURE_MESSAGE)
    return data, mime, "Pollinations"


def generate_image(prompt, location=None):
    text = " ".join(str(prompt or "").split())
    if not text:
        raise ImageGenerationError("لم تُقدّم وصفاً للصورة؛ لم تُنشأ أي صورة.")
    config = cloud_config()
    if config and config["provider"] == "OpenAI-compatible":
        try:
            data, mime, source = _openai_image(config, text)
            return {"image": data, "mime": mime, "source": source, "prompt": text}
        except ImageGenerationError:
            pass
    try:
        data, mime, source = _pollinations_image(text)
        return {"image": data, "mime": mime, "source": source, "prompt": text}
    except ImageGenerationError:
        pass
    raise ImageGenerationError(IMAGE_FAILURE_MESSAGE)


def _config_value(env_names, secret_paths=None):
    for name in env_names:
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return None


def _gemini_config():
    keys = gemini_keys()
    if not keys:
        return None
    return {
        "provider": "Gemini",
        "api_key": keys[0],
        "model": os.environ.get("GEMINI_MODEL", "").strip()
        or GEMINI_DEFAULT_MODEL,
        "grounding": GEMINI_GROUNDING,
    }


def _openai_compatible_config():
    key = _config_value(("OPENAI_API_KEY",))
    if not key:
        return None
    return {
        "provider": "OpenAI-compatible",
        "api_key": key,
        "base_url": _config_value(("OPENAI_BASE_URL",))
        or OPENAI_DEFAULT_BASE_URL,
        "model": _config_value(("OPENAI_MODEL",)) or OPENAI_DEFAULT_MODEL,
    }


def _groq_config():
    key = _config_value(("GROQ_API_KEY",))
    if not key:
        return None
    return {
        "provider": "Groq",
        "api_key": key,
        "base_url": normalize_groq_base_url(_config_value(("GROQ_BASE_URL",))),
        "model": _config_value(("GROQ_MODEL",)) or GROQ_DEFAULT_MODEL,
    }


def _openrouter_config():
    key = _config_value(("OPENROUTER_API_KEY",))
    if not key:
        return None
    return {
        "provider": "OpenRouter",
        "api_key": key,
        "base_url": _config_value(("OPENROUTER_BASE_URL",))
        or OPENROUTER_DEFAULT_BASE_URL,
        "model": _config_value(("OPENROUTER_MODEL",))
        or OPENROUTER_DEFAULT_MODEL,
    }


def cloud_config():
    return (
        _gemini_config()
        or _openai_compatible_config()
        or _groq_config()
        or _openrouter_config()
    )


def fallback_configs():
    return [
        config
        for config in (
            _openai_compatible_config(),
            _groq_config(),
            _openrouter_config(),
        )
        if config
    ]


def is_cloud_configured():
    return cloud_config() is not None


def cloud_model_name():
    config = cloud_config()
    return config["model"] if config else None


def cloud_provider_label():
    config = cloud_config()
    return config["provider"] if config else None


def with_language_guard(messages, search_context="", location=None):
    editable_prompts = [
        message["content"]
        for message in messages
        if message.get("role") == "system" and message.get("content")
    ]
    conversation = [
        message for message in messages if message.get("role") != "system"
    ]
    parts = []
    if search_context:
        parts.append(search_context)
    parts.append(current_datetime_context(location))
    parts.extend(
        [
            *editable_prompts,
            LANGUAGE_GUARD,
            INTERNET_RULE,
            FRESHNESS_RULE,
            SOURCES_RULE,
            SPEED_RULE,
            FORMAT_RULE,
        ]
    )
    location_text = location_context(location)
    if location_text:
        parts.append(location_text)
    system_content = "\n\n".join(parts)
    return [{"role": "system", "content": system_content}] + conversation


def _grounding_sources(response):
    sources = []
    for candidate in getattr(response, "candidates", None) or []:
        metadata = getattr(candidate, "grounding_metadata", None)
        for chunk in getattr(metadata, "grounding_chunks", None) or []:
            web = getattr(chunk, "web", None)
            uri = getattr(web, "uri", None)
            if not uri:
                continue
            title = getattr(web, "title", None)
            sources.append({"title": str(title or ""), "url": str(uri)})
    return sources


def send_message(
    messages,
    model=None,
    temperature=DEFAULT_TEMPERATURE,
    search_context="",
    location=None,
    grounding_required=False,
    sources=None,
):
    cloud = cloud_config()
    if not cloud:
        logger.error("send_message called without a configured cloud provider")
        raise ConfigurationError()
    if cloud["provider"] != "Gemini":
        return _send_cloud_message(
            cloud, messages, model, temperature, search_context, location
        )

    try:
        return _send_gemini_with_failover(
            cloud,
            messages,
            model,
            temperature,
            search_context,
            location,
            grounding_required=grounding_required,
            sources=sources,
        )
    except QuotaExhaustedError as quota_error:
        fallbacks = fallback_configs()
        if not fallbacks:
            raise
        last_error = quota_error
        fallback_saw_quota = False
        for fallback in fallbacks:
            try:
                logger.warning(
                    "Gemini quota exhausted; falling back to %s", fallback["provider"]
                )
                return _send_cloud_message(
                    fallback, messages, None, temperature, search_context, location
                )
            except Exception as error:
                last_error = error
                fallback_saw_quota = fallback_saw_quota or _is_rate_limit_error(error)
                logger.warning(
                    "Fallback provider %s failed: %s",
                    fallback["provider"],
                    type(error).__name__,
                )
        if fallback_saw_quota:
            raise QuotaExhaustedError() from last_error
        raise ChatProviderError() from last_error


def _send_gemini_with_failover(
    config,
    messages,
    model=None,
    temperature=DEFAULT_TEMPERATURE,
    search_context="",
    location=None,
    grounding_required=False,
    sources=None,
):
    keys = gemini_keys()
    if not keys:
        raise ConfigurationError()
    last_error = None
    saw_quota = False
    for _ in range(len(keys)):
        key = _current_gemini_key()
        try:
            return _send_gemini_message(
                config,
                messages,
                model,
                temperature,
                search_context,
                location,
                api_key=key,
                grounding_required=grounding_required,
                sources=sources,
            )
        except Exception as error:
            last_error = error
            if _is_rate_limit_error(error):
                saw_quota = True
                logger.warning("Gemini key hit a rate limit; rotating to the next key")
                _rotate_gemini_key()
                continue
            raise ChatProviderError() from error
    if saw_quota:
        raise QuotaExhaustedError() from last_error
    raise ChatProviderError() from last_error


def _send_gemini_message(
    config,
    messages,
    model=None,
    temperature=DEFAULT_TEMPERATURE,
    search_context="",
    location=None,
    api_key=None,
    grounding_required=False,
    sources=None,
):
    if GenaiClient is None or genai_types is None:
        raise RuntimeError(
            "مكتبة google-genai غير مثبتة؛ نفّذ: python -m pip install -r requirements.txt"
        )
    requested_model = model or config["model"]
    guarded = with_language_guard(messages, search_context, location)

    conversation = []
    for item in guarded[1:]:
        content = str(item.get("content") or "").strip()
        if not content:
            continue
        role = "model" if item.get("role") == "assistant" else "user"
        if conversation and conversation[-1]["role"] == role:
            conversation[-1]["content"] += "\n\n" + content
        else:
            conversation.append({"role": role, "content": content})
    if conversation and conversation[0]["role"] == "model":
        conversation.pop(0)
    if not conversation:
        raise RuntimeError("لا توجد رسائل مستخدم صالحة لإرسالها إلى Gemini.")

    contents = [
        genai_types.Content(
            role=item["role"],
            parts=[genai_types.Part(text=item["content"])],
        )
        for item in conversation
    ]
    use_grounding = bool(config.get("grounding")) or grounding_required
    tools = (
        [genai_types.Tool(google_search=genai_types.GoogleSearch())]
        if use_grounding
        else []
    )
    generation_config = genai_types.GenerateContentConfig(
        system_instruction=guarded[0]["content"],
        temperature=temperature,
        tools=tools,
    )
    logger.info(
        "Gemini request: model=%s grounding=%s turns=%d",
        requested_model,
        use_grounding,
        len(contents),
    )
    try:
        client = GenaiClient(api_key=api_key or config["api_key"])
        response = client.models.generate_content(
            model=requested_model,
            contents=contents,
            config=generation_config,
        )
        grounding_sources = _grounding_sources(response)
        if sources is not None:
            sources.extend(grounding_sources)
        text = response.text or ""
        if use_grounding and not grounding_sources and search_context.strip():
            logger.warning(
                "Gemini grounding returned no sources; retrying with web search results"
            )
            try:
                retry_guarded = with_language_guard(messages, search_context, location)
                retry_config = genai_types.GenerateContentConfig(
                    system_instruction=retry_guarded[0]["content"],
                    temperature=temperature,
                    tools=[],
                )
                response = client.models.generate_content(
                    model=requested_model,
                    contents=contents,
                    config=retry_config,
                )
                text = response.text or ""
            except Exception as error:
                logger.warning("Grounding fallback request failed: %s", error)
    except Exception as error:
        logger.exception("Gemini generate_content failed")
        raise RuntimeError(f"Gemini API: {type(error).__name__}: {error}") from error
    if not text.strip():
        logger.warning("Gemini returned an empty response for model %s", requested_model)
        raise RuntimeError("Gemini أعاد رداً فارغاً؛ أعد المحاولة أو غيّر الصياغة.")
    return text


def _cloud_endpoint(config, operation):
    path = "models" if operation == "models" else "chat/completions"
    return f"{config['base_url'].rstrip('/')}/{path}"


def _api_error_text(error):
    body = getattr(error, "body", None)
    message = ""
    if isinstance(body, dict):
        detail = body.get("error")
        if isinstance(detail, dict):
            message = str(detail.get("message") or "")
        elif detail:
            message = str(detail)
    if not message:
        message = str(getattr(error, "message", None) or error)
    return " ".join(str(message).split())


def _cloud_error_hint(error, config, requested_model):
    status = getattr(error, "status_code", None)
    error_type = type(error).__name__
    provider = config["provider"]
    if status == 401 or error_type == "AuthenticationError":
        return (
            f"المفتاح غير صالح أو منتهي الصلاحية؛ تحقق من مفتاح {provider} "
            "في متغيرات البيئة."
        )
    if status == 403 or error_type == "PermissionDeniedError":
        return f"المفتاح لا يملك صلاحية هذا الطلب أو أن حساب {provider} مقيّد."
    if status == 404 or error_type == "NotFoundError":
        return (
            f"الموديل «{requested_model}» غير موجود أو غير متاح لدى {provider}؛ "
            "راجع اسم الموديل في متغيرات البيئة."
        )
    if status == 429 or error_type == "RateLimitError":
        return f"تجاوزت حد الطلبات أو الرصيد المتاح؛ راجع حدود حساب {provider}."
    if status == 400 or error_type == "BadRequestError":
        return "الطلب مرفوض؛ راجع اسم الموديل وصياغة الرسائل والمعاملات."
    if error_type in ("APIConnectionError", "APITimeoutError"):
        return "تعذّر الوصول إلى الخادم؛ تحقق من الشبكة ومن صحة الرابط."
    if error_type == "ImportError":
        return "ثبّت المتطلبات: python -m pip install -r requirements.txt"
    return "راجع المفتاح والرابط واسم الموديل، أو أعد المحاولة لاحقاً."


def _format_cloud_error(error, config, requested_model, operation="chat"):
    error_type = type(error).__name__
    status = getattr(error, "status_code", None)
    status_text = f"، HTTP {status}" if status else ""
    action = "طلب الموديلات" if operation == "models" else "طلب المحادثة"
    lines = [
        f"{config['provider']} API: فشل {action} ({error_type}{status_text}).",
        f"ما أرسله الخادم: {_api_error_text(error)}",
        f"الرابط: {_cloud_endpoint(config, operation)}",
    ]
    if operation == "chat":
        lines.append(f"الموديل المطلوب: {requested_model}")
    lines.append(f"السبب المحتمل: {_cloud_error_hint(error, config, requested_model)}")
    return "\n".join(lines)


def _send_cloud_message(
    config, messages, model, temperature, search_context, location=None
):
    try:
        from openai import OpenAI
    except ImportError:
        raise RuntimeError(
            "الوضع السحابي يحتاج حزمة openai؛ نفّذ: "
            "python -m pip install -r requirements.txt"
        ) from None
    requested_model = model or config["model"]
    try:
        client = OpenAI(api_key=config["api_key"], base_url=config["base_url"])
        response = client.chat.completions.create(
            model=requested_model,
            messages=with_language_guard(messages, search_context, location),
            temperature=temperature,
        )
    except Exception as error:
        detail = _format_cloud_error(error, config, requested_model, "chat")
        raise RuntimeError(detail) from error
    return response.choices[0].message.content or ""


def verify_cloud_config():
    config = cloud_config()
    if config is None:
        return False, "لا يوجد مزوّد سحابي مُعدّ؛ اضبط GEMINI_API_KEY."
    if config["provider"] == "Gemini":
        if GenaiClient is None or genai_types is None:
            return False, (
                "مكتبة google-genai غير مثبتة؛ نفّذ: "
                "python -m pip install -r requirements.txt"
            )
        try:
            client = GenaiClient(api_key=config["api_key"])
            client.models.generate_content(
                model=config["model"],
                contents="رد بكلمة واحدة: ok",
                config=genai_types.GenerateContentConfig(max_output_tokens=8),
            )
            return True, f"Gemini يعمل بالموديل {config['model']}."
        except Exception as error:
            return False, f"Gemini API: {type(error).__name__}: {error}"
    try:
        from openai import OpenAI
    except ImportError:
        return False, (
            "الوضع السحابي يحتاج حزمة openai؛ نفّذ: "
            "python -m pip install -r requirements.txt"
        )
    requested_model = config["model"]
    try:
        client = OpenAI(api_key=config["api_key"], base_url=config["base_url"])
        data = client.models.list().data
        ids = sorted(str(item.id) for item in data if getattr(item, "id", None))
    except Exception as error:
        return False, _format_cloud_error(error, config, requested_model, "models")
    if not ids:
        return False, f"لم يُرجع {config['base_url']} أي موديلات."
    if requested_model in ids:
        return True, f"الرابط يعمل والموديل {requested_model} متاح."
    lowered = requested_model.lower()
    close = [item for item in ids if item.lower().startswith(lowered)]
    if close:
        return False, (
            f"الرابط يعمل لكن الاسم «{requested_model}» غير مطابق تماماً؛ "
            f"الأقرب: {', '.join(close[:5])}."
        )
    sample = ", ".join(ids[:12])
    return False, (
        f"الرابط يعمل لكن الموديل «{requested_model}» غير متاح. "
        f"الموديلات المتاحة: {sample}{' ...' if len(ids) > 12 else ''}"
    )


