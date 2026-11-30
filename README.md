# ALAN.ai

منصة **ALAN.ai** — منصة الذكاء الاصطناعي العربية المتكاملة. تعمل بالكامل على السحابة عبر Google Gemini مع Google Search Grounding، دون أي اعتماد على جهاز محلي.

الاسم الرسمي في جميع الملفات هو **ALAN.ai**، مع الكتابات البديلة `alan. ai` و `alan ai` في وسوم SEO وبيانات JSON-LD.

## المزوّد والبحث المباشر

- المزوّد الأساسي: Google Gemini عبر مكتبة `google-genai` والموديل `gemini-3.8-flash`.
- المفاتيح تُقرأ من `GEMINI_API_KEYS` (مفصولة بفواصل) مع الرجوع إلى `GEMINI_API_KEY`؛ وعند ظهور خطأ 429 يُنتقل إلى المفتاح التالي تلقائياً.
- إذا استنفدت كل مفاتيح Gemini الحصة، يتم التحويل تلقائياً إلى مزوّد OpenAI-compatible أو Groq أو OpenRouter عند إعداد مفتاحه.
- أداة Google Search Grounding مفعّلة افتراضياً (`GEMINI_GROUNDING=1`)، فيبحث Gemini في الإنترنت تلقائياً ويجيب بأحدث المعلومات مع مصادرها.
- يمكن إيقاف البحث المباشر بضبط `GEMINI_GROUNDING=0`.
- مزوّدون سحابيون بدلاء متاحون اختيارياً: OpenAI-compatible و Groq و OpenRouter (بدون أي مكوّن محلي).

## التشغيل محلياً

```powershell
python -m pip install -r requirements.txt
Copy-Item .env.example .env
python main.py
```

ثم افتح `http://localhost:8000`. الخلفية FastAPI + Uvicorn.

## النشر على Render

الملف `render.yaml` جاهز:

```yaml
services:
  - type: web
    name: alan-ai
    runtime: python
    buildCommand: pip install -r requirements.txt
    startCommand: uvicorn main:app --host 0.0.0.0 --port $PORT
    healthCheckPath: /api/health
```

خطوات الرفع:

1. ارفع المجلد إلى مستودع Git (لا ترفع `.env` ولا `.venv`).
2. في Render اربط المستودع؛ سيقرأ `render.yaml` تلقائياً ويطلب قيمة `GEMINI_API_KEY` دون تخزينها في الملف.
3. أو على أي استضافة أخرى استخدم `Procfile`: `web: uvicorn main:app --host 0.0.0.0 --port $PORT`.
4. بعد النشر افتح `https://<Your-App-URL>/api/health`; يجب أن ترى `status=ok` و `provider=Gemini`.
5. استبدل الروابط `https://alan.ai/` في `index.html` و `robots.txt` و `sitemap.xml` بعنوان النشر الفعلي، ثم أضف الموقع إلى Google Search Console.

## متغيرات البيئة

مطلوب للنشر: `GEMINI_API_KEY` (سري، يُضبط في لوحة الاستضافة).

اختيارية: `GEMINI_API_KEYS` و `GEMINI_MODEL` (الافتراضي `gemini-3.8-flash`) و `GEMINI_GROUNDING` و `PORT` و `ALAN_HOST` و `ALAN_PORT` و `OPENAI_API_KEY` و `OPENAI_BASE_URL` و `OPENAI_MODEL` و `OPENAI_IMAGE_MODEL` و `GROQ_API_KEY` و `GROQ_BASE_URL` و `GROQ_MODEL` و `OPENROUTER_API_KEY` و `OPENROUTER_BASE_URL` و `OPENROUTER_MODEL` و `ALAN_LOCATION*` و `ALAN_IP_*` و `ALAN_REVERSE_*` و `ALAN_IMAGE_*` و `ALAN_TRANSLATE_*`.

لا توجد مفاتيح سرية مكتوبة داخل الكود؛ القائمة الكاملة في `.env.example`.

## الملفات

- `index.html` — SEO وJSON-LD والشعار العلوي وواجهة المحادثة.
- `script.js` — ربط الواجهة بـ `/api/*` وعرض الردود والصور.
- `styles.css` — التصميم الداكن ودعم RTL.
- `assistant.py` — منطق Gemini والبحث والموقع وتوليد الصور.
- `main.py` — تطبيق FastAPI وواجهات API.
- `Procfile` و `render.yaml` — تشغيل سحابي عبر uvicorn على `$PORT`.
- `requirements.txt` و `.env.example` — الحزم ونموذج البيئة.
- `favicon.svg` و `og-image.svg` و `robots.txt` و `sitemap.xml` و `manifest.webmanifest`.

## واجهات API

- `GET /api/health` — الحالة والمزوّد ووضع التشغيل السحابي.
- `GET /api/config` — الموديل والوضع وتفعيل البحث المباشر.
- `GET /api/location` و `POST /api/location/browser` و `POST /api/location/manual` — تحديد الموقع.
- `POST /api/chat` — الردود مع Google Search Grounding وتوليد الصور.
