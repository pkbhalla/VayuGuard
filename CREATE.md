Build **VayuGuard**, a production-grade, Vercel-deployable GenAI assistant that helps families and communities navigate severe winter smog and urban air pollution.

### 1. Problem Statement & Core Objectives
- **Target Audience:** Urban families, vulnerable household members (children, elderly, respiratory/cardiac patients), and neighborhood communities/RWAs dealing with severe seasonal smog and urban pollution.
- **Core Capabilities:**
  1. **Live Environmental Grounding:** Resolve the user's city/location via the free Open-Meteo Geocoding & Air Quality APIs (`us_aqi`, `pm2_5`, `pm10`), with support for a manual AQI override and a graceful regional fallback.
  2. **Deterministic Impact Baseline:** Compute baseline indoor PM2.5 exposure (`µg/m³`) from outdoor PM2.5 infiltration rates and indoor cooking fuel emissions, plus weekly commute carbon footprint (`kg CO₂e/week`) and achievable reduction potentials.
  3. **GenAI Tailored Action Plan:** Use `gemini-2.5-flash` with Pydantic Structured Outputs (`response_schema`) to generate three hyperlocal recommendations tailored to the user's location, household size, vulnerability status, commute mode/distance, cooking setup, and indoor filtration:
     - **Low-Emission Daily Routine**
     - **Indoor Air Quality (IAQ) Hack**
     - **Sustainable Alternative**
  4. **Direct Impact & Community Action:** Pair every recommendation with quantified personal health impact (`µg/m³` PM2.5 avoided) and community airshed impact (`kg CO₂e/week` and soot prevented), plus a one-click copyable WhatsApp/RWA neighborhood smog advisory.

### 2. Project Architecture (Vercel Zero-Config FastAPI)
Structure the repository cleanly with strict separation of concerns and zero heavy ML dependencies (no `pandas`/`numpy`) so Vercel serverless cold starts stay under 1.5 seconds:
- `app.py`: FastAPI entrypoint (`app = FastAPI()`) with `/api/health`, `/api/plan`, static serving from `public/`, HTTP security headers (CSP, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`), `Cache-Control: public, max-age=300`, and an IP sliding-window rate limiter (15 req/min).
- `impact_engine.py`: Pydantic data models (`UserProfile`, `AirQualitySnapshot`, `MitigationPlan`, `PlanResponse`), async Open-Meteo client, deterministic PM2.5/CO₂e math, Gemini `google-genai` async structured output call, and a deterministic offline fallback plan if `GEMINI_API_KEY` is absent or rate-limited.
- `public/index.html` & `public/app.js`: Zero-framework, accessible frontend with `localStorage` response caching (5-minute TTL) and strict `textContent` DOM construction.
- `test_engine.py`: Automated `pytest` suite covering AQI severity classification, indoor PM2.5/CO₂e math, Pydantic XSS regex rejection (`422`), mocked `/api/plan` integration (`200`), security headers, and rate-limit enforcement (`429`).
- `requirements.txt` & `README.md`: Lean dependencies (`fastapi`, `google-genai`, `httpx`, `pydantic`, `pytest`) and local/Vercel deployment instructions.

### 3. Engineering & Judging Standards
- **Code Quality:** Modular functions, full Python type annotations, strict-mode JS IIFE, and zero hardcoded secrets.
- **Security:** Keep `GEMINI_API_KEY` strictly server-side via environment variables; validate and regex-sanitize all user strings; never use `innerHTML` with dynamic or AI-generated strings.
- **Efficiency:** Async non-blocking HTTP/Gemini calls (`httpx.AsyncClient`, `client.aio.models.generate_content`), edge/browser caching, and minimal package footprint.
- **Accessibility (WCAG AA):** Semantic HTML landmarks, explicit `<label>` associations, keyboard `:focus-visible` outlines, `aria-live="polite"` status updates, High-Contrast mode toggle, and `A-` / `A+` font-size scaling controls.
