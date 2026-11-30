import base64
import os
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

import assistant

ROOT = Path(__file__).resolve().parent
HOST = os.environ.get("ALAN_HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT") or os.environ.get("ALAN_PORT", "8000"))

app = FastAPI(
    title="ALAN.ai API",
    description="واجهة خلفية لمنصة ALAN.ai مبنية بـ FastAPI وGoogle Gemini.",
    version="1.0.0",
)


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
    return {
        "site_name": "ALAN.ai",
        "mode": "cloud",
        "models": models,
        "provider": provider,
        "model_error": error,
        "default_model": assistant.cloud_model_name(),
        "modes": list(assistant.PRESETS),
        "default_mode": assistant.DEFAULT_MODE,
        "grounding_enabled": bool(
            assistant.cloud_config() and assistant.cloud_config().get("grounding")
        ),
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


@app.post("/api/chat")
def chat(payload: ChatRequest, request: Request):
    message = (payload.message or "").strip()
    if not message:
        raise HTTPException(status_code=400, detail="Empty message")

    location = payload.location or assistant.detect_location(
        assistant.client_ip_from_headers(request.headers)
    )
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

    cloud = assistant.cloud_config()
    grounding = bool(cloud and cloud.get("grounding"))
    search_info = {
        "used": grounding,
        "provider": "Google Search Grounding" if grounding else None,
        "error": None,
    }
    search_context = ""

    model = payload.model or assistant.cloud_model_name()
    try:
        reply = assistant.send_message(
            messages,
            model=model,
            search_context=search_context,
            location=location,
        )
    except Exception as error:
        return JSONResponse(
            status_code=502,
            content={
                "reply": f"تعذّر الحصول على الرد: {type(error).__name__}: {error}",
                "search": search_info,
                "image": None,
                "location": location,
            },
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
            image = {"error": str(error)}

    return {
        "reply": reply,
        "search": search_info,
        "image": image,
        "location": location,
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host=HOST, port=PORT)
