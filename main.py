import base64
import logging
import os
import traceback
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

import assistant

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("alan.ai")

ROOT = Path(__file__).resolve().parent
HOST = os.environ.get("ALAN_HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT") or os.environ.get("ALAN_PORT", "8000"))

app = FastAPI(
    title="ALAN.ai API",
    description="واجهة خلفية لمنصة ALAN.ai مبنية بـ FastAPI وGoogle Gemini.",
    version="1.0.0",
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


class ChatRequest(BaseModel):
    message: str
    messages: list = []
    model: Optional[str] = None
    mode: Optional[str] = None
    location: Optional[dict] = None


class BrowserLocationRequest(BaseModel):
    lat: float
    lon: float
    accuracy: Optional[float] = None


class ManualLocationRequest(BaseModel):
    value: str


def available_models():
    config = assistant.cloud_config()
    if not config:
        return [], None, "لا يوجد مزوّد سحابي مُعدّ؛ اضبط GEMINI_API_KEY."
    return [config["model"]], config["provider"], None


@app.get("/")
def index():
    return FileResponse(ROOT / "index.html")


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


def _friendly_chat_message(error):
    if isinstance(error, assistant.ChatProviderError):
        return error.user_message
    return assistant.ChatProviderError.user_message


def _chat_error(status_code, error, search_info=None, location=None):
    message = _friendly_chat_message(error)
    logger.error(
        "chat error %s (%s): %s", status_code, type(error).__name__, error
    )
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


def _collect_web_results(query, location):
    results = []
    errors = []
    web_results, web_error = assistant.search_web(
        query, max_results=5, location=location
    )
    if web_error:
        errors.append(web_error)
    results.extend(web_results)
    country_code = str((location or {}).get("country_code") or "")
    rss_results, rss_error = assistant._search_news_rss(query, 5, country_code)
    if rss_error:
        errors.append(rss_error)
    else:
        results = list(rss_results) + results
    return _dedupe_results(results)[:5], errors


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


@app.post("/api/chat")
def chat(payload: ChatRequest, request: Request):
    search_info = {"used": False, "provider": None, "error": None, "results": []}
    location = None
    try:
        message = (payload.message or "").strip()
        if not message:
            raise HTTPException(status_code=400, detail="Empty message")

        cloud = assistant.cloud_config()
        if not cloud:
            return _chat_error(
                500, assistant.ConfigurationError(), search_info, location
            )

        grounding = bool(cloud.get("grounding"))
        needs_search = assistant.needs_live_search(message)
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
            "error": None,
            "results": [],
        }
        try:
            location = payload.location or assistant.detect_location(
                assistant.client_ip_from_headers(request.headers)
            )
        except Exception:
            logger.warning("Location detection failed; continuing without location")
            logger.debug(traceback.format_exc())
            location = None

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

        web_results = []
        search_context = ""
        if needs_search:
            query = assistant.localize_search_query(message, location)
            web_results, search_errors = _collect_web_results(query, location)
            search_context = assistant.format_search_context(web_results)
            if not web_results and search_errors:
                search_info["error"] = "; ".join(search_errors)
            logger.info(
                "freshness search: query=%s results=%d errors=%d",
                query,
                len(web_results),
                len(search_errors),
            )

        logger.info(
            "chat request: provider=%s model=%s grounding=%s fresh=%s",
            cloud["provider"],
            payload.model or cloud["model"],
            grounding,
            needs_search,
        )
        grounding_sources = []
        try:
            reply = assistant.send_message(
                messages,
                model=payload.model or cloud["model"],
                search_context=search_context,
                location=location,
                grounding_required=needs_search,
                sources=grounding_sources,
            )
        except Exception as error:
            logger.exception("Gemini request failed in /api/chat")
            traceback.print_exc()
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
        )[:5]
        search_info["results"] = used_sources
        reply_with_sources = reply + _sources_block(used_sources)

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
                logger.warning("Image generation failed: %s", error)
                image = {
                    "error": "تعذّر توليد الصورة حالياً. يُرجى المحاولة لاحقاً."
                }

        return {
            "reply": reply_with_sources,
            "search": search_info,
            "image": image,
            "location": location,
        }
    except HTTPException:
        raise
    except Exception as error:
        logger.exception("Unhandled error in /api/chat")
        traceback.print_exc()
        search_info["error"] = _friendly_chat_message(error)
        return _chat_error(500, error, search_info, location)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host=HOST, port=PORT)
