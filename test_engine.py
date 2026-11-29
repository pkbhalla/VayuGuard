"""Automated unit and API integration tests for VayuGuard."""

import asyncio
import json
from unittest.mock import AsyncMock, MagicMock, patch
from fastapi.testclient import TestClient

from app import app, _ip_request_log
from impact_engine import (
    DEFAULT_OPENROUTER_MODEL,
    OPENROUTER_CHAT_URL,
    AirQualitySnapshot,
    UserProfile,
    classify_aqi,
    compute_baseline_metrics,
    fetch_live_air_quality,
    generate_mitigation_plan,
)

client = TestClient(app)


def setup_function():
    _ip_request_log.clear()


def test_classify_aqi_boundaries():
    assert classify_aqi(45) == "Good"
    assert classify_aqi(95) == "Satisfactory"
    assert classify_aqi(180) == "Moderate"
    assert classify_aqi(275) == "Poor"
    assert classify_aqi(360) == "Very Poor"
    assert classify_aqi(450) == "Severe"


def test_baseline_metrics_calculation():
    profile = UserProfile(
        city="Delhi",
        household_size=4,
        vulnerable_members=True,
        commute_mode="petrol_car",
        daily_commute_km=20.0,
        cooking_fuel="lpg_no_chimney",
        indoor_filtration="none_open_windows",
    )
    aq = AirQualitySnapshot(
        city_resolved="Delhi, India",
        aqi=350,
        pm2_5=200.0,
        pm10=320.0,
        source="open-meteo-live",
        severity_band="Very Poor",
    )
    metrics = compute_baseline_metrics(profile, aq)
    # 200 * 0.85 + 42 = 212.0 µg/m³
    assert metrics["estimated_indoor_pm25_ug"] == 212.0
    # 20 km * 6 days * 0.192 kg/km = 23.04 kg CO2e/week
    assert metrics["weekly_commute_co2_kg"] == 23.04
    assert metrics["achievable_pm25_drop_ug"] > 150.0


def test_manual_aqi_override_skips_network():
    aq = asyncio.run(fetch_live_air_quality("Meerut", manual_aqi=410))
    assert aq.aqi == 410
    assert aq.source == "user-override"
    assert aq.severity_band == "Severe"


def test_health_and_static_index():
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json() == {"status": "ok", "service": "vayuguard"}

    index = client.get("/")
    assert index.status_code == 200
    assert "VayuGuard" in index.text
    assert index.headers["X-Frame-Options"] == "DENY"

    js = client.get("/app.js")
    assert js.status_code == 200
    assert "use strict" in js.text


def test_api_plan_endpoint_validation_and_security_headers(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    # Reject XSS/script injection in city field via Pydantic regex
    bad_resp = client.post(
        "/api/plan",
        json={
            "city": "<script>alert(1)</script>",
            "household_size": 3,
            "vulnerable_members": False,
            "commute_mode": "two_wheeler",
            "daily_commute_km": 12,
            "cooking_fuel": "lpg_chimney",
            "indoor_filtration": "sealed_windows_only",
        },
    )
    assert bad_resp.status_code == 422

    # Valid request with mocked AQI fetcher (works cleanly with or without GEMINI_API_KEY)
    mock_aq = AirQualitySnapshot(
        city_resolved="Chennai, India",
        aqi=92,
        pm2_5=34.0,
        pm10=58.0,
        source="open-meteo-live",
        severity_band="Satisfactory",
    )
    with patch("impact_engine.fetch_live_air_quality", new=AsyncMock(return_value=mock_aq)):
        ok_resp = client.post(
            "/api/plan",
            json={
                "city": "Chennai",
                "household_size": 2,
                "vulnerable_members": False,
                "commute_mode": "public_transit",
                "daily_commute_km": 10,
                "cooking_fuel": "induction_electric",
                "indoor_filtration": "sealed_windows_only",
            },
        )
    assert ok_resp.status_code == 200
    assert ok_resp.headers["X-Content-Type-Options"] == "nosniff"
    data = ok_resp.json()
    assert data["air_quality"]["city_resolved"] == "Chennai, India"
    assert len(data["plan"]["recommendations"]) == 3


def test_rate_limiter_enforced(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    payload = {
        "city": "Meerut",
        "household_size": 4,
        "vulnerable_members": True,
        "commute_mode": "two_wheeler",
        "daily_commute_km": 15,
        "cooking_fuel": "lpg_chimney",
        "indoor_filtration": "sealed_windows_only",
        "manual_aqi": 320,
    }
    for _ in range(15):
        res = client.post("/api/plan", json=payload)
        assert res.status_code == 200

    blocked = client.post("/api/plan", json=payload)
    assert blocked.status_code == 429


def test_openrouter_plan_generation_and_fence_parsing(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test-key")
    monkeypatch.delenv("OPENROUTER_MODEL", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    sample_plan = {
        "headline": "OpenRouter Smog Plan for Delhi (AQI 350)",
        "recommendations": [
            {
                "category": "Low-Emission Routine",
                "title": "Shift Commute to Metro",
                "steps": "Take metro 3 days per week and avoid peak traffic idling.",
                "direct_health_impact": "Cuts roadside PM2.5 inhalation spikes.",
                "community_airshed_impact": "Saves 4.5 kg CO2e per week.",
                "estimated_pm25_reduction_ug": 18.0,
                "estimated_co2_saved_kg_week": 4.5,
            },
            {
                "category": "Indoor Air Quality Hack",
                "title": "Seal Gaps & Run HEPA",
                "steps": "Seal door sweeps and run a HEPA purifier on medium overnight.",
                "direct_health_impact": "Lowers bedroom PM2.5 by 60 ug/m3.",
                "community_airshed_impact": "Lowers neighborhood respiratory flare-ups.",
                "estimated_pm25_reduction_ug": 60.0,
                "estimated_co2_saved_kg_week": 0.5,
            },
            {
                "category": "Sustainable Alternative",
                "title": "Switch to Electric Induction",
                "steps": "Use induction for boiling and tempering with exhaust fan on.",
                "direct_health_impact": "Avoids indoor cooking PM2.5 spikes.",
                "community_airshed_impact": "Reduces urban black carbon.",
                "estimated_pm25_reduction_ug": 24.0,
                "estimated_co2_saved_kg_week": 3.0,
            },
        ],
        "community_advisory_message": "Delhi AQI 350: avoid open burning and carpool today.",
    }
    wrapped_content = f"<think>{{internal reasoning}}</think>\n```json\n{json.dumps(sample_plan)}\n```"

    mock_response = MagicMock()
    mock_response.raise_for_status = MagicMock()
    mock_response.json.return_value = {
        "choices": [{"message": {"content": wrapped_content}}]
    }

    captured = {}

    async def fake_post(url, headers=None, json=None):
        captured["url"] = url
        captured["headers"] = headers
        captured["json"] = json
        return mock_response

    profile = UserProfile(
        city="Delhi",
        household_size=4,
        vulnerable_members=True,
        commute_mode="petrol_car",
        daily_commute_km=16.0,
        cooking_fuel="lpg_no_chimney",
        indoor_filtration="sealed_windows_only",
        manual_aqi=350,
    )

    with patch("impact_engine.httpx.AsyncClient.post", side_effect=fake_post):
        result = asyncio.run(generate_mitigation_plan(profile))

    assert captured["url"] == OPENROUTER_CHAT_URL
    assert captured["headers"]["Authorization"] == "Bearer sk-or-test-key"
    assert captured["json"]["model"] == DEFAULT_OPENROUTER_MODEL
    assert DEFAULT_OPENROUTER_MODEL == "perplexity/pplx-decider-flash-v1.3:free"
    assert result.plan.headline == "OpenRouter Smog Plan for Delhi (AQI 350)"
    assert len(result.plan.recommendations) == 3


def test_openrouter_failure_falls_back_gracefully(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test-key")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    profile = UserProfile(
        city="Delhi",
        household_size=3,
        vulnerable_members=False,
        commute_mode="two_wheeler",
        daily_commute_km=10.0,
        cooking_fuel="lpg_chimney",
        indoor_filtration="sealed_windows_only",
        manual_aqi=280,
    )

    with patch("impact_engine.httpx.AsyncClient.post", side_effect=RuntimeError("network error")):
        result = asyncio.run(generate_mitigation_plan(profile))

    assert "Delhi" in result.plan.headline
    assert len(result.plan.recommendations) == 3
