import base64
import hashlib
import hmac
import logging
import os
import threading
import time
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

import assistant
import auth

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("alan.ai")

ROOT = Path(__file__).resolve().parent
HOST = os.environ.get("ALAN_HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT") or os.environ.get("ALAN_PORT", "8000"))
MAX_BODY_BYTES = 65536
MAX_MESSAGE_CHARS = 4000
SEARCH_CACHE_TTL = 120
SEARCH_RESULT_LIMIT = 3

_allowed_origins = [
    origin.strip()
    for origin in os.environ.get("ALLOWED_ORIGINS", "https://alan.ai").split(",")
    if origin.strip()
]

app = FastAPI(
    title="ALAN.ai API",
    description="واجهة خلفية لمنصة ALAN.ai مبنية بـ FastAPI وGoogle Gemini.",
    version="1.0.0",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "X-Admin-Token"],
)


@app.on_event("startup")
def startup():
    cloud = assistant.cloud_config()
    key_configured = bool(os.environ.get("GEMINI_API_KEY", "").strip())
    logger.info(
        "ALAN.ai startup: provider=%s model=%s key_configured=%s grounding=%s",
        cloud["provider"] if cloud else None,
        cloud["model"] if cloud else None,
        key_configured,
        bool(cloud and cloud.get("grounding")),
    )
    if not key_configured:
        logger.warning("GEMINI_API_KEY is not set; /api/chat will return a clear error")


@app.middleware("http")
async def security_and_size(request: Request, call_next):
    length = request.headers.get("content-length") or ""
    if length.isdigit() and int(length) > MAX_BODY_BYTES:
        return JSONResponse(status_code=413, content={"detail": "الطلب كبير جداً."})
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; base-uri 'self'; object-src 'none'; "
        "frame-ancestors 'none'; form-action 'self'; "
        "script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com data:; "
        "img-src 'self' data: https:; connect-src 'self';"
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Strict-Transport-Security"] = (
        "max-age=31536000; includeSubDomains"
    )
    return response


class ChatRequest(BaseModel):
    message: str
    messages: list = []
    model: Optional[str] = None
    mode: Optional[str] = None
    location: Optional[dict] = None
    conversation_id: Optional[str] = None


class BrowserLocationRequest(BaseModel):
    lat: float
    lon: float
    accuracy: Optional[float] = None


class ManualLocationRequest(BaseModel):
    value: str


class SignupRequest(BaseModel):
    username: str
    password: str
    accept_terms: bool = False


class LoginRequest(BaseModel):
    username: str
    password: str


class RecoverRequest(BaseModel):
    username: str
    recovery_code: str
    new_password: str


def _auth_error(error):
    return JSONResponse(status_code=error.status_code, content={"detail": error.message})


def available_models():
    config = assistant.cloud_config()
    if not config:
        return [], None, "لا يوجد مزوّد سحابي مُعدّ؛ اضبط GEMINI_API_KEY."
    return [config["model"]], config["provider"], None


@app.get("/")
def index():
    return FileResponse(ROOT / "index.html")


@app.get("/privacy")
def privacy():
    return FileResponse(ROOT / "privacy.html", media_type="text/html")


@app.get("/terms")
def terms():
    return FileResponse(ROOT / "terms.html", media_type="text/html")


@app.get("/styles.css")
def styles():
    return FileResponse(ROOT / "styles.css", media_type="text/css")


@app.get("/script.js")
def script():
    return FileResponse(ROOT / "script.js", media_type="application/javascript")


@app.get("/favicon.svg")
def favicon():
    return FileResponse(ROOT / "favicon.svg", media_type="image/svg+xml")


@app.get("/og-image.svg")
def og_image():
    return FileResponse(ROOT / "og-image.svg", media_type="image/svg+xml")


@app.get("/manifest.webmanifest")
def manifest():
    return FileResponse(ROOT / "manifest.webmanifest", media_type="application/manifest+json")


@app.get("/robots.txt")
def robots():
    return FileResponse(ROOT / "robots.txt", media_type="text/plain")


@app.get("/sitemap.xml")
def sitemap():
    return FileResponse(ROOT / "sitemap.xml", media_type="application/xml")


@app.get("/api/health")
def health():
    models, provider, error = available_models()
    return {
        "status": "ok",
        "site": "ALAN.ai",
        "mode": "cloud",
        "provider": provider,
        "models_available": len(models),
        "model_error": error,
    }


@app.get("/api/config")
def config():
    models, provider, error = available_models()
    cloud = assistant.cloud_config()
    return {
        "site_name": "ALAN.ai",
        "mode": "cloud",
        "models": models,
        "provider": provider,
        "model_error": error,
        "default_model": cloud["model"] if cloud else None,
        "modes": list(assistant.PRESETS),
        "default_mode": assistant.DEFAULT_MODE,
        "grounding_enabled": bool(cloud and cloud.get("grounding")),
    }


@app.get("/api/location")
def detect_client_location(request: Request):
    return assistant.detect_location(assistant.client_ip_from_headers(request.headers))


@app.post("/api/location/browser")
def browser_location(payload: BrowserLocationRequest):
    return assistant.location_from_coordinates(payload.lat, payload.lon, payload.accuracy)


@app.post("/api/location/manual")
def manual_location(payload: ManualLocationRequest):
    return assistant.parse_manual_location(payload.value)


@app.post("/api/auth/signup")
def signup(payload: SignupRequest):
    try:
        user_id, code = auth.signup(
            payload.username, payload.password, payload.accept_terms
        )
        response = JSONResponse(
            content={
                "ok": True,
                "recovery_code": code,
                "warning": "احفظ هذا الرمز الآن؛ لا يمكن استرجاعه لاحقاً.",
            }
        )
        return auth.session_response(response, auth.create_session(user_id))
    except auth.AuthError as error:
        return _auth_error(error)


@app.post("/api/auth/login")
def login(payload: LoginRequest, request: Request):
    try:
        user_id = auth.login(payload.username, payload.password, request)
        response = JSONResponse(content={"ok": True})
        return auth.session_response(response, auth.create_session(user_id))
    except auth.AuthError as error:
        return _auth_error(error)


@app.post("/api/auth/logout")
def logout():
    return auth.clear_session(JSONResponse(content={"ok": True}))


@app.get("/api/auth/me")
def me(request: Request):
    try:
        user_id = auth.current_user_id(request)
    except auth.AuthError as error:
        if error.status_code == 401:
            return {"authenticated": False}
        return _auth_error(error)
    return {"authenticated": True, "username": auth.username_for(user_id)}


@app.post("/api/auth/recover")
def recover(payload: RecoverRequest, request: Request):
    try:
        new_code = auth.recover(
            payload.username, payload.recovery_code, payload.new_password, request
        )
        return {
            "ok": True,
            "recovery_code": new_code,
            "warning": "احفظ هذا الرمز الجديد؛ لا يمكن استرجاعه لاحقاً.",
        }
    except auth.AuthError as error:
        return _auth_error(error)


@app.delete("/api/auth/delete")
def delete_account(request: Request):
    try:
        user_id = auth.current_user_id(request)
        auth.delete_account(user_id)
        return auth.clear_session(JSONResponse(content={"ok": True}))
    except auth.AuthError as error:
        return _auth_error(error)


@app.get("/api/conversations")
def conversations(request: Request):
    try:
        return {"items": auth.list_conversations(auth.current_user_id(request))}
    except auth.AuthError as error:
        return _auth_error(error)


@app.post("/api/conversations")
def new_conversation(request: Request):
    try:
        user_id = auth.current_user_id(request)
        return {"id": auth.create_conversation(user_id)}
    except auth.AuthError as error:
        return _auth_error(error)


@app.delete("/api/conversations/{conversation_id}")
def remove_conversation(conversation_id: str, request: Request):
    try:
        auth.delete_conversation(auth.current_user_id(request), conversation_id)
        return {"ok": True}
    except auth.AuthError as error:
        return _auth_error(error)


@app.get("/api/conversations/{conversation_id}/messages")
def conversation_messages(conversation_id: str, request: Request):
    try:
        user_id = auth.current_user_id(request)
        auth.get_conversation(user_id, conversation_id)
        return {"items": auth.list_messages(user_id, conversation_id)}
    except auth.AuthError as error:
        return _auth_error(error)


def _friendly_chat_message(error):
    if isinstance(error, assistant.ChatProviderError):
        return error.user_message
    return assistant.ChatProviderError.user_message


def _chat_error(status_code, error, search_info=None, location=None):
    message = _friendly_chat_message(error)
    logger.error("chat error %s (%s)", status_code, type(error).__name__)
    content = {
        "detail": message,
        "reply": message,
        "search": search_info
        or {"used": False, "provider": None, "error": message, "results": []},
        "image": None,
        "location": location,
    }
    return JSONResponse(status_code=status_code, content=content)


def _dedupe_results(items):
    seen = set()
    results = []
    for item in items:
        key = str(item.get("url") or "").strip() or str(item.get("title") or "").strip()
        if not key or key in seen:
            continue
        seen.add(key)
        results.append(item)
    return results


NO_RESULTS_CONTEXT = (
    "نتائج البحث الحي: لم تُعثر على نتائج موثوقة لهذا السؤال. "
    "لا تستخدم ذاكرتك للمعلومات الحالية أو المتغيرة، وقل صراحة إنك لم تتمكن "
    "من التحقق من المعلومة الحالية."
)
NO_RESULTS_REPLY = (
    "لم أتمكن من التحقق من المعلومات الحالية الآن؛ يُرجى المحاولة لاحقاً "
    "أو إعادة صياغة السؤال."
)

_search_cache = {}
_search_cache_lock = threading.Lock()


def _cached_search(key, producer):
    now = time.monotonic()
    with _search_cache_lock:
        entry = _search_cache.get(key)
        if entry and entry["expires"] > now:
            return entry["value"], True
    value = producer()
    with _search_cache_lock:
        if len(_search_cache) > 256:
            for old_key in list(_search_cache)[:64]:
                if _search_cache[old_key]["expires"] <= now:
                    _search_cache.pop(old_key, None)
        _search_cache[key] = {"value": value, "expires": now + SEARCH_CACHE_TTL}
    return value, False


def _collect_web_results(query, location):
    results = []
    errors = []
    web_results, web_error = assistant.search_web(
        query,
        max_results=SEARCH_RESULT_LIMIT,
        location=location,
        errors_out=errors,
    )
    if web_error and web_error not in errors:
        errors.append(web_error)
    results.extend(web_results)
    country_code = str((location or {}).get("country_code") or "")
    rss_results, rss_error = assistant._search_news_rss(
        query, SEARCH_RESULT_LIMIT, country_code
    )
    if rss_error:
        errors.append(rss_error)
    else:
        results = list(rss_results) + results
    deduped = _dedupe_results(results)[:SEARCH_RESULT_LIMIT]
    if errors:
        logger.warning("web search errors: %s", "; ".join(errors))
    return deduped, errors


def _search_for_question(message, location):
    if not assistant.requires_web_search(message):
        return False, "", [], [], "", False
    query = assistant.localize_search_query(message, location)
    country_code = str((location or {}).get("country_code") or "")
    cache_key = f"{query.casefold()}|{country_code}"

    def produce():
        web_results, errors = _collect_web_results(query, location)
        context = assistant.format_search_context(web_results) or NO_RESULTS_CONTEXT
        return web_results, errors, context

    (web_results, errors, search_context), cached = _cached_search(cache_key, produce)
    logger.info(
        "freshness search: results=%d errors=%d cached=%s",
        len(web_results),
        len(errors),
        cached,
    )
    return True, query, web_results, errors, search_context, cached


def _sources_block(sources):
    if not sources:
        return ""
    lines = ["", "**المصادر:**"]
    for source in sources[:5]:
        title = " ".join(str(source.get("title") or "").split())
        url = str(source.get("url") or "").strip()
        label = title or url or "مصدر"
        label = label.replace("[", "(").replace("]", ")")
        if url.startswith(("http://", "https://")):
            lines.append(f"- [{label}]({url.replace(')', '%29')})")
        else:
            lines.append(f"- {label}")
    return "\n".join(lines)


def _debug_allowed(request):
    token = os.environ.get("ADMIN_TOKEN", "").strip()
    provided = request.headers.get("X-Admin-Token", "")
    if token:
        return hmac.compare_digest(provided, token)
    return os.environ.get("APP_ENV", "development").strip().lower() != "production"


@app.get("/api/debug-search")
def debug_search(request: Request, q: str = ""):
    if not _debug_allowed(request):
        return JSONResponse(status_code=404, content={"detail": "غير موجود."})
    message = (q or "").strip()
    location = None
    try:
        location = assistant.detect_location(
            assistant.client_ip_from_headers(request.headers)
        )
    except Exception:
        logger.warning("debug search: location detection failed")
    (
        needs_search,
        query,
        results,
        errors,
        search_context,
        cached,
    ) = _search_for_question(message, location)
    cloud = assistant.cloud_config()
    grounding = bool(cloud and cloud.get("grounding"))
    methods = []
    primary = "none"
    if needs_search:
        if grounding and cloud and cloud["provider"] == "Gemini":
            methods.append("grounding")
        if assistant.DDGS is not None:
            methods.append("duckduckgo")
        source_tags = {str(item.get("source") or "") for item in results}
        if "news rss" in source_tags:
            methods.append("news rss")
        if "news rss" in source_tags:
            primary = "news rss"
        elif "duckduckgo" in source_tags:
            primary = "duckduckgo"
        elif grounding:
            primary = "grounding"
        elif methods:
            primary = methods[0]
    return {
        "query": message,
        "search_triggered": needs_search,
        "current_info": assistant.requires_web_search(message),
        "method": primary,
        "methods": methods,
        "result_count": len(results),
        "titles": [str(item.get("title") or "") for item in results[:3]],
        "error": "; ".join(errors) if errors else None,
        "grounding_enabled": grounding,
        "provider": cloud["provider"] if cloud else None,
        "cached": cached,
        "search_context_preview": search_context[:300],
    }


@app.post("/api/chat")
def chat(payload: ChatRequest, request: Request):
    search_info = {"used": False, "provider": None, "error": None, "results": []}
    location = None
    try:
        try:
            user_id = auth.current_user_id(request)
        except auth.AuthError as error:
            return _auth_error(error)

        message = (payload.message or "").strip()
        if not message:
            raise HTTPException(status_code=400, detail="Empty message")
        if len(message) > MAX_MESSAGE_CHARS:
            raise HTTPException(status_code=413, detail="Message too long")

        cloud = assistant.cloud_config()
        if not cloud:
            return _chat_error(
                500, assistant.ConfigurationError(), search_info, location
            )

        try:
            location = payload.location or assistant.detect_location(
                assistant.client_ip_from_headers(request.headers)
            )
        except Exception:
            logger.warning("Location detection failed; continuing without location")
            location = None

        grounding = bool(cloud.get("grounding"))
        (
            needs_search,
            query,
            web_results,
            search_errors,
            search_context,
            cached,
        ) = _search_for_question(message, location)
        if needs_search:
            provider = (
                "Google Search Grounding"
                if cloud["provider"] == "Gemini"
                else "DuckDuckGo / Google News RSS"
            )
        elif grounding:
            provider = "Google Search Grounding"
        else:
            provider = None
        search_info = {
            "used": bool(provider),
            "provider": provider,
            "error": (
                "; ".join(search_errors)
                if needs_search and not web_results and search_errors
                else None
            ),
            "results": [],
            "cached": cached,
        }

        mode = payload.mode if payload.mode in assistant.PRESETS else assistant.DEFAULT_MODE
        history = [
            {"role": item.get("role"), "content": str(item.get("content") or "")}
            for item in payload.messages
            if item.get("role") in ("user", "assistant") and item.get("content")
        ][-20:]
        messages = (
            [{"role": "system", "content": assistant.PRESETS[mode]}] + history
            + [{"role": "user", "content": message}]
        )

        logger.info(
            "chat request: provider=%s model=%s grounding=%s fresh=%s cached=%s",
            cloud["provider"],
            payload.model or cloud["model"],
            grounding,
            needs_search,
            cached,
        )
        grounding_sources = []
        try:
            reply = assistant.send_message(
                messages,
                model=payload.model or cloud["model"],
                temperature=assistant.DEFAULT_TEMPERATURE,
                search_context=search_context,
                location=location,
                grounding_required=needs_search,
                sources=grounding_sources,
            )
        except Exception as error:
            logger.exception("Gemini request failed in /api/chat")
            status_code = (
                429 if isinstance(error, assistant.QuotaExhaustedError) else 500
            )
            search_info["error"] = _friendly_chat_message(error)
            return _chat_error(status_code, error, search_info, location)

        used_sources = _dedupe_results(
            grounding_sources
            + [
                {"title": item.get("title") or "", "url": item.get("url") or ""}
                for item in web_results
            ]
        )[:SEARCH_RESULT_LIMIT]
        search_info["results"] = used_sources
        if needs_search and not used_sources:
            logger.warning("fresh question answered without verified sources")
            reply = NO_RESULTS_REPLY
            if not search_info["error"]:
                search_info["error"] = "No search results available"
        reply_with_sources = reply
        if assistant.wants_sources(message):
            if used_sources:
                reply_with_sources = reply + _sources_block(used_sources)
            else:
                reply_with_sources = (
                    reply + "\n\nلا توجد مصادر متاحة حالياً لهذا السؤال."
                )

        image = None
        if assistant.wants_image(message):
            prompt = assistant.build_image_prompt(message, location)
            try:
                generated = assistant.generate_image(prompt, location)
                encoded = base64.b64encode(generated["image"]).decode("ascii")
                image = {
                    "data_url": f"data:{generated['mime']};base64,{encoded}",
                    "mime": generated["mime"],
                    "prompt": generated["prompt"],
                    "source": generated["source"],
                }
            except Exception as error:
                logger.warning("Image generation failed: %s", type(error).__name__)
                image = {
                    "error": "تعذّر توليد الصورة حالياً. يُرجى المحاولة لاحقاً."
                }

        try:
            if payload.conversation_id:
                conversation_id = auth.get_conversation(
                    user_id, payload.conversation_id
                )
            else:
                conversation_id = auth.create_conversation(user_id, message[:60])
            auth.save_message(user_id, conversation_id, "user", message)
            auth.save_message(user_id, conversation_id, "assistant", reply_with_sources)
        except auth.AuthError as error:
            return _auth_error(error)
        except Exception:
            logger.exception("Conversation storage failed")
            return JSONResponse(
                status_code=500, content={"detail": "تعذّر حفظ المحادثة."}
            )

        return {
            "reply": reply_with_sources,
            "search": search_info,
            "image": image,
            "location": location,
            "conversation_id": conversation_id,
        }
    except HTTPException:
        raise
    except Exception as error:
        logger.exception("Unhandled error in /api/chat")
        search_info["error"] = _friendly_chat_message(error)
        return _chat_error(500, error, search_info, location)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host=HOST, port=PORT)
