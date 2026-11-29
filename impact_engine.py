"""Core environmental modeling, live AQI grounding, and GenAI advisory engine."""

from __future__ import annotations

import json
import logging
import os
import re
from typing import Literal
import httpx
from google import genai
from google.genai import types
from pydantic import BaseModel, Field

logger = logging.getLogger("vayuguard.engine")

OPEN_METEO_GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
OPEN_METEO_AQ_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
OPENROUTER_CHAT_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_OPENROUTER_MODEL = "perplexity/pplx-decider-flash-v1.3:free"

# Emission & exposure factors grounded in CPCB / WHO urban air quality baselines
COMMUTE_EF_KG_CO2_PER_KM = {
    "petrol_car": 0.192,
    "diesel_car": 0.171,
    "two_wheeler": 0.082,
    "public_transit": 0.035,
    "walk_cycle": 0.0,
}

COOKING_PM25_INDOOR_UG = {
    "biomass_wood": 180.0,
    "kerosene": 95.0,
    "lpg_no_chimney": 42.0,
    "lpg_chimney": 18.0,
    "induction_electric": 5.0,
}

PURIFIER_INFILTRATION_FACTOR = {
    "none_open_windows": 0.85,
    "sealed_windows_only": 0.55,
    "diy_box_fan_hepa": 0.30,
    "commercial_hepa": 0.18,
}


class UserProfile(BaseModel):
    city: str = Field(..., min_length=2, max_length=80, pattern=r"^[a-zA-Z0-9\s,.-]+$")
    household_size: int = Field(..., ge=1, le=20)
    vulnerable_members: bool = Field(default=False)
    commute_mode: Literal[
        "petrol_car", "diesel_car", "two_wheeler", "public_transit", "walk_cycle"
    ]
    daily_commute_km: float = Field(..., ge=0.0, le=200.0)
    cooking_fuel: Literal[
        "biomass_wood", "kerosene", "lpg_no_chimney", "lpg_chimney", "induction_electric"
    ]
    indoor_filtration: Literal[
        "none_open_windows", "sealed_windows_only", "diy_box_fan_hepa", "commercial_hepa"
    ]
    manual_aqi: int | None = Field(default=None, ge=10, le=999)


class AirQualitySnapshot(BaseModel):
    city_resolved: str
    aqi: int
    pm2_5: float
    pm10: float
    source: Literal["open-meteo-live", "user-override", "regional-fallback"]
    severity_band: str


class ActionRecommendation(BaseModel):
    category: Literal["Low-Emission Routine", "Indoor Air Quality Hack", "Sustainable Alternative"]
    title: str = Field(..., max_length=120)
    steps: str = Field(..., max_length=400)
    direct_health_impact: str = Field(..., max_length=240)
    community_airshed_impact: str = Field(..., max_length=240)
    estimated_pm25_reduction_ug: float
    estimated_co2_saved_kg_week: float


class MitigationPlan(BaseModel):
    headline: str
    recommendations: list[ActionRecommendation]
    community_advisory_message: str


class PlanResponse(BaseModel):
    air_quality: AirQualitySnapshot
    baseline_metrics: dict[str, float]
    plan: MitigationPlan


def classify_aqi(aqi: int) -> str:
    if aqi <= 50:
        return "Good"
    if aqi <= 100:
        return "Satisfactory"
    if aqi <= 200:
        return "Moderate"
    if aqi <= 300:
        return "Poor"
    if aqi <= 400:
        return "Very Poor"
    return "Severe"


async def fetch_live_air_quality(city: str, manual_aqi: int | None = None) -> AirQualitySnapshot:
    """Fetches real-time PM2.5, PM10, and US/EU AQI from Open-Meteo with graceful fallback."""
    if manual_aqi is not None:
        estimated_pm25 = round(manual_aqi * 0.62, 1)
        return AirQualitySnapshot(
            city_resolved=city.strip().title(),
            aqi=manual_aqi,
            pm2_5=estimated_pm25,
            pm10=round(estimated_pm25 * 1.65, 1),
            source="user-override",
            severity_band=classify_aqi(manual_aqi),
        )

    try:
        async with httpx.AsyncClient(timeout=4.5) as client:
            geo_resp = await client.get(
                OPEN_METEO_GEOCODE_URL,
                params={"name": city.strip(), "count": 1, "language": "en", "format": "json"},
            )
            geo_resp.raise_for_status()
            geo_data = geo_resp.json()

            results = geo_data.get("results")
            if not results:
                raise ValueError(f"City not found: {city}")

            loc = results[0]
            lat, lon = loc["latitude"], loc["longitude"]
            resolved_name = f"{loc['name']}, {loc.get('country', '')}".strip(", ")

            aq_resp = await client.get(
                OPEN_METEO_AQ_URL,
                params={
                    "latitude": lat,
                    "longitude": lon,
                    "current": "us_aqi,pm10,pm2_5",
                },
            )
            aq_resp.raise_for_status()
            current = aq_resp.json().get("current", {})

            aqi = int(current.get("us_aqi") or 180)
            pm2_5 = float(current.get("pm2_5") or round(aqi * 0.6, 1))
            pm10 = float(current.get("pm10") or round(pm2_5 * 1.6, 1))

            return AirQualitySnapshot(
                city_resolved=resolved_name,
                aqi=aqi,
                pm2_5=round(pm2_5, 1),
                pm10=round(pm10, 1),
                source="open-meteo-live",
                severity_band=classify_aqi(aqi),
            )
    except Exception as exc:
        logger.warning("Open-Meteo fallback triggered for %s: %s", city, exc)
        fallback_aqi = 240
        return AirQualitySnapshot(
            city_resolved=city.strip().title(),
            aqi=fallback_aqi,
            pm2_5=148.0,
            pm10=245.0,
            source="regional-fallback",
            severity_band=classify_aqi(fallback_aqi),
        )


def compute_baseline_metrics(profile: UserProfile, aq: AirQualitySnapshot) -> dict[str, float]:
    """Deterministic calculation of household indoor PM2.5 exposure and weekly emissions."""
    infiltration = PURIFIER_INFILTRATION_FACTOR[profile.indoor_filtration]
    cooking_load = COOKING_PM25_INDOOR_UG[profile.cooking_fuel]

    # Estimated indoor PM2.5 concentration (µg/m³)
    indoor_pm25 = round((aq.pm2_5 * infiltration) + cooking_load, 1)

    # Potential indoor PM2.5 if upgraded to HEPA + clean cooking
    optimal_indoor_pm25 = round((aq.pm2_5 * 0.18) + 5.0, 1)
    max_pm25_drop = round(max(0.0, indoor_pm25 - optimal_indoor_pm25), 1)

    # Weekly commute CO2e (kg) assuming 6 active days/week
    ef = COMMUTE_EF_KG_CO2_PER_KM[profile.commute_mode]
    weekly_commute_co2_kg = round(profile.daily_commute_km * 6 * ef, 2)

    # Potential weekly CO2e saved by shifting 50% of trips to metro/bus/active transit
    shift_ef = max(0.0, ef - COMMUTE_EF_KG_CO2_PER_KM["public_transit"])
    potential_weekly_co2_saved_kg = round(profile.daily_commute_km * 3 * shift_ef, 2)

    return {
        "estimated_indoor_pm25_ug": indoor_pm25,
        "optimal_indoor_pm25_ug": optimal_indoor_pm25,
        "achievable_pm25_drop_ug": max_pm25_drop,
        "weekly_commute_co2_kg": weekly_commute_co2_kg,
        "potential_weekly_co2_saved_kg": potential_weekly_co2_saved_kg,
    }


def _deterministic_fallback_plan(
    profile: UserProfile, aq: AirQualitySnapshot, metrics: dict[str, float]
) -> MitigationPlan:
    """Guaranteed high-value offline/fallback response if GEMINI_API_KEY is missing or rate-limited."""
    half_drop = round(metrics["achievable_pm25_drop_ug"] * 0.55, 1)
    co2_save = max(1.5, metrics["potential_weekly_co2_saved_kg"])

    recs = [
        ActionRecommendation(
            category="Low-Emission Routine",
            title="Shift Peak-Hour Trips & Eliminate Idling",
            steps=(
                f"Batch errands outside 7–10 AM and 6–9 PM inversion peaks in {aq.city_resolved}. "
                f"Replace 3 days/week of {profile.commute_mode.replace('_', ' ')} travel with metro/bus or carpooling."
            ),
            direct_health_impact=(
                f"Cuts acute roadside PM2.5 inhalation spikes by ~40% during daily {profile.daily_commute_km} km travel."
            ),
            community_airshed_impact=(
                f"Prevents {co2_save} kg CO2e and ~{round(co2_save * 1.8, 1)} g of tailpipe soot/NOx per week."
            ),
            estimated_pm25_reduction_ug=round(aq.pm2_5 * 0.15, 1),
            estimated_co2_saved_kg_week=co2_save,
        ),
        ActionRecommendation(
            category="Indoor Air Quality Hack",
            title="Positive-Pressure Seal & DIY MERV-13 / HEPA Box Fan",
            steps=(
                "Seal door/window gaps with damp towels or weatherstripping during Severe/Very Poor hours. "
                "Run a box fan taped to a MERV-13/HEPA filter in the main bedroom 2 hours before sleep."
            ),
            direct_health_impact=(
                f"Drops indoor PM2.5 from {metrics['estimated_indoor_pm25_ug']} µg/m³ down by ~{half_drop} µg/m³, "
                f"protecting your household of {profile.household_size}."
            ),
            community_airshed_impact=(
                "Reduces neighborhood acute respiratory clinic visits without high-wattage HVAC energy draw."
            ),
            estimated_pm25_reduction_ug=half_drop,
            estimated_co2_saved_kg_week=0.8,
        ),
        ActionRecommendation(
            category="Sustainable Alternative",
            title="Zero-Burn Waste & Clean Induction Cooking Transition",
            steps=(
                "Compost dry leaves/kitchen waste instead of open burning, and use electric induction "
                "or a high-suction exhaust hood during tempering (tadka) to eliminate indoor black carbon."
            ),
            direct_health_impact=(
                "Eliminates short-term indoor cooking peaks that exceed 150 µg/m³ in closed winter kitchens."
            ),
            community_airshed_impact=(
                "Prevents localized biomass smoke plumes that trap ground-level smog during winter inversions."
            ),
            estimated_pm25_reduction_ug=round(metrics["achievable_pm25_drop_ug"] * 0.35, 1),
            estimated_co2_saved_kg_week=4.2,
        ),
    ]

    return MitigationPlan(
        headline=f"{aq.severity_band} Smog Action Plan for {aq.city_resolved} (AQI {aq.aqi})",
        recommendations=recs,
        community_advisory_message=(
            f"SMOG ALERT ({aq.city_resolved} - AQI {aq.aqi}, PM2.5 {aq.pm2_5} µg/m³): "
            "Please avoid burning dry leaves/trash, turn off vehicle engines at gates/signals, "
            "and keep windows sealed between 6 PM and 10 AM. Share carpools for morning school/office runs!"
        ),
    )


def _extract_json_object(raw_text: str) -> str:
    """Extracts a JSON object string from raw LLM output, handling think tags and markdown fences."""
    cleaned = re.sub(r"<think>.*?</think>", "", raw_text, flags=re.DOTALL).strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*\})\s*```", cleaned, flags=re.DOTALL)
    if fence_match:
        return fence_match.group(1).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        return cleaned[start : end + 1]
    return cleaned


async def _generate_plan_openrouter(prompt: str, api_key: str, model: str) -> MitigationPlan:
    """Calls OpenRouter chat completions API and validates structured JSON into MitigationPlan."""
    schema_hint = json.dumps(MitigationPlan.model_json_schema(), separators=(",", ":"))
    system_prompt = (
        "You are VayuGuard. Respond with ONLY a valid JSON object (no markdown, no extra commentary) "
        f"matching this JSON Schema: {schema_hint}. "
        "Keep title <= 120 chars, steps <= 400 chars, direct_health_impact <= 240 chars, "
        "and community_airshed_impact <= 240 chars."
    )
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "HTTP-Referer": os.environ.get("OPENROUTER_SITE_URL", "https://vayuguard.vercel.app"),
        "X-Title": "VayuGuard",
    }
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.3,
    }

    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(OPENROUTER_CHAT_URL, headers=headers, json=payload)
        resp.raise_for_status()
        data = resp.json()

    content = data["choices"][0]["message"]["content"]
    if not isinstance(content, str) or not content.strip():
        raise ValueError("Empty content returned from OpenRouter")
    return MitigationPlan.model_validate_json(_extract_json_object(content))


async def _generate_plan_gemini(prompt: str, api_key: str) -> MitigationPlan:
    """Calls Google Gemini API with native Pydantic structured output."""
    client = genai.Client(api_key=api_key)
    response = await client.aio.models.generate_content(
        model="gemini-2.5-flash",
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=MitigationPlan,
            temperature=0.3,
        ),
    )
    return MitigationPlan.model_validate_json(response.text)


async def generate_mitigation_plan(profile: UserProfile) -> PlanResponse:
    """Orchestrates live AQI retrieval, deterministic physics baselines, and GenAI structured output."""
    aq = await fetch_live_air_quality(profile.city, profile.manual_aqi)
    metrics = compute_baseline_metrics(profile, aq)

    prompt = (
        "You are VayuGuard, an urban air-quality and public-health advisor for families and communities.\n"
        f"Location: {aq.city_resolved} | Current AQI: {aq.aqi} ({aq.severity_band}) | "
        f"PM2.5: {aq.pm2_5} µg/m³ | PM10: {aq.pm10} µg/m³.\n"
        f"Household: {profile.household_size} members (Vulnerable children/elderly/asthma: {profile.vulnerable_members}).\n"
        f"Daily Commute: {profile.daily_commute_km} km via {profile.commute_mode}.\n"
        f"Cooking Fuel: {profile.cooking_fuel} | Current Indoor Filtration: {profile.indoor_filtration}.\n"
        f"Calculated Baseline Indoor PM2.5: {metrics['estimated_indoor_pm25_ug']} µg/m³ "
        f"(Achievable reduction: {metrics['achievable_pm25_drop_ug']} µg/m³). "
        f"Weekly Commute CO2e: {metrics['weekly_commute_co2_kg']} kg.\n\n"
        "Generate exactly 3 actionable recommendations covering:\n"
        "1. 'Low-Emission Routine'\n"
        "2. 'Indoor Air Quality Hack'\n"
        "3. 'Sustainable Alternative'\n"
        "Explain the direct personal health impact and community airshed impact clearly with realistic numbers, "
        "plus a ready-to-share WhatsApp/RWA neighborhood advisory message."
    )

    openrouter_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    openrouter_model = os.environ.get("OPENROUTER_MODEL", DEFAULT_OPENROUTER_MODEL).strip() or DEFAULT_OPENROUTER_MODEL
    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()

    try:
        if openrouter_key:
            plan = await _generate_plan_openrouter(prompt, openrouter_key, openrouter_model)
        elif gemini_key:
            plan = await _generate_plan_gemini(prompt, gemini_key)
        else:
            plan = _deterministic_fallback_plan(profile, aq, metrics)
    except Exception as exc:
        logger.error("GenAI generation failed, using deterministic fallback: %s", exc)
        plan = _deterministic_fallback_plan(profile, aq, metrics)

    return PlanResponse(air_quality=aq, baseline_metrics=metrics, plan=plan)