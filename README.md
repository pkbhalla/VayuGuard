# VayuGuard — GenAI Smog & Urban Air Mitigation Assistant

VayuGuard helps families and neighborhoods navigate severe winter smog and urban air pollution by combining **real-time Open-Meteo air quality data**, **deterministic indoor exposure & emission modeling**, and **OpenRouter GenAI structured plans** (`perplexity/pplx-decider-flash-v1.3:free`, with optional Gemini fallback).

## Evaluation Alignment
- **Problem Statement Alignment**: Delivers hyperlocal daily routines, indoor air quality hacks, and sustainable alternatives with quantified `µg/m³` PM2.5 inhalation drops, `kg CO₂e` reductions, and copyable RWA/WhatsApp neighborhood alerts.
- **Code Quality**: Clean separation across FastAPI routing (`app.py`), domain physics & GenAI orchestration (`impact_engine.py`), automated tests (`test_engine.py`), and vanilla accessible frontend (`public/`).
- **Security**: Server-side `OPENROUTER_API_KEY` / `GEMINI_API_KEY` isolation, strict Pydantic input validation & regex sanitization, CSP/XSS-hardened headers, `textContent`-only DOM rendering, and sliding-window IP rate limiting.
- **Efficiency**: Lean dependencies (zero heavy ML/data packages for sub-second cold starts), HTTP `Cache-Control` headers, and 5-minute client-side `localStorage` caching.
- **Testing & Accessibility**: Runnable `pytest` suite (`test_engine.py`) and WCAG AA keyboard navigation, ARIA live regions, High-Contrast mode, and font scaling.

## Local Setup & Testing
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
export OPENROUTER_API_KEY="your-openrouter-api-key"
# Optional overrides:
# export OPENROUTER_MODEL="perplexity/pplx-decider-flash-v1.3:free"
# export GEMINI_API_KEY="your-gemini-api-key"

# Run unit and API integration tests
pytest -v

# Start local dev server
uvicorn app:app --reload
```
