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
        or {"used": False, "provider": None, "error": message},
        "image": None,
        "location": location,
    }
    return JSONResponse(status_code=status_code, content=content)


@app.post("/api/chat")
def chat(payload: ChatRequest, request: Request):
    search_info = {"used": False, "provider": None, "error": None}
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
        search_info = {
            "used": grounding,
            "provider": "Google Search Grounding" if grounding else None,
            "error": None,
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

        logger.info(
            "chat request: provider=%s model=%s grounding=%s",
            cloud["provider"],
            payload.model or cloud["model"],
            grounding,
        )
        try:
            reply = assistant.send_message(
                messages,
                model=payload.model or cloud["model"],
                search_context="",
                location=location,
            )
        except Exception as error:
            logger.exception("Gemini request failed in /api/chat")
            traceback.print_exc()
            status_code = (
                429 if isinstance(error, assistant.QuotaExhaustedError) else 500
            )
            search_info["error"] = _friendly_chat_message(error)
            return _chat_error(status_code, error, search_info, location)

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
            "reply": reply,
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
