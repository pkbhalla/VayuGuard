"use strict";

(() => {
  const CACHE_PREFIX = "vayuguard_plan_v1_";
  const CACHE_TTL_MS = 5 * 60 * 1000;
  let fontScale = 1.0;

  const form = document.getElementById("profile-form");
  const statusRegion = document.getElementById("status-region");
  const resultsContainer = document.getElementById("results-container");
  const submitBtn = document.getElementById("submit-btn");

  // Accessibility controls
  document.getElementById("btn-font-inc").addEventListener("click", () => {
    fontScale = Math.min(1.3, +(fontScale + 0.1).toFixed(2));
    document.documentElement.style.setProperty("--font-scale", `${fontScale}rem`);
  });

  document.getElementById("btn-font-dec").addEventListener("click", () => {
    fontScale = Math.max(0.85, +(fontScale - 0.1).toFixed(2));
    document.documentElement.style.setProperty("--font-scale", `${fontScale}rem`);
  });

  document.getElementById("btn-contrast").addEventListener("click", (e) => {
    const active = document.body.classList.toggle("high-contrast");
    e.currentTarget.setAttribute("aria-pressed", String(active));
  });

  function createEl(tag, className, text) {
    const el = document.createElement(tag);
    if (className) el.className = className;
    if (text !== undefined && text !== null) el.textContent = String(text);
    return el;
  }

  function renderPlan(data) {
    resultsContainer.replaceChildren();
    const { air_quality: aq, baseline_metrics: metrics, plan } = data;

    // 1. Live Air Quality & Baseline Metrics Grid
    const grid = createEl("div", "metrics-grid");

    const aqiBox = createEl("div", "metric-box");
    aqiBox.append(
      createEl("span", "badge", `${aq.severity_band} (${aq.source})`),
      createEl("span", "metric-val", `AQI ${aq.aqi}`),
      createEl("small", null, `${aq.city_resolved} • PM2.5: ${aq.pm2_5} µg/m³`)
    );

    const indoorBox = createEl("div", "metric-box");
    indoorBox.append(
      createEl("span", "badge", "Indoor Exposure"),
      createEl("span", "metric-val", `${metrics.estimated_indoor_pm25_ug} µg/m³`),
      createEl("small", null, `Drop potential: -${metrics.achievable_pm25_drop_ug} µg/m³`)
    );

    const co2Box = createEl("div", "metric-box");
    co2Box.append(
      createEl("span", "badge", "Commute Footprint"),
      createEl("span", "metric-val", `${metrics.weekly_commute_co2_kg} kg/wk`),
      createEl("small", null, `Saveable: ${metrics.potential_weekly_co2_saved_kg} kg CO₂e/wk`)
    );

    grid.append(aqiBox, indoorBox, co2Box);
    resultsContainer.appendChild(grid);

    // 2. Headline
    resultsContainer.appendChild(createEl("h3", null, plan.headline));

    // 3. Three Pillar Recommendations (XSS-safe textContent DOM building)
    plan.recommendations.forEach((rec) => {
      const card = createEl("article", "rec-card");
      card.append(
        createEl("span", "badge", rec.category),
        createEl("h4", null, rec.title),
        createEl("p", null, rec.steps)
      );

      const impactPair = createEl("div", "impact-pair");

      const healthDiv = createEl("div");
      healthDiv.append(
        createEl("strong", null, `Personal Health (-${rec.estimated_pm25_reduction_ug} µg/m³): `),
        document.createTextNode(rec.direct_health_impact)
      );

      const commDiv = createEl("div");
      commDiv.append(
        createEl("strong", null, `Community Airshed (-${rec.estimated_co2_saved_kg_week} kg CO₂e/wk): `),
        document.createTextNode(rec.community_airshed_impact)
      );

      impactPair.append(healthDiv, commDiv);
      card.appendChild(impactPair);
      resultsContainer.appendChild(card);
    });

    // 4. Copyable Community / RWA Advisory
    const advisoryBox = createEl("div", "advisory-box");
    const advisoryText = createEl("p", null, plan.community_advisory_message);
    const copyBtn = createEl("button", null, "Copy RWA / WhatsApp Neighborhood Alert");
    copyBtn.type = "button";
    copyBtn.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(plan.community_advisory_message);
        copyBtn.textContent = "Copied to Clipboard!";
      } catch (_) {
        copyBtn.textContent = "Copy failed — please select and copy text";
      }
      setTimeout(() => {
        copyBtn.textContent = "Copy RWA / WhatsApp Neighborhood Alert";
      }, 2500);
    });

    advisoryBox.append(
      createEl("strong", null, "Community / RWA Broadcast Message"),
      advisoryText,
      copyBtn
    );
    resultsContainer.appendChild(advisoryBox);
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const formData = new FormData(form);
    const manualAqiRaw = formData.get("manual_aqi");

    const payload = {
      city: String(formData.get("city") || "").trim(),
      household_size: Number(formData.get("household_size")),
      vulnerable_members: formData.get("vulnerable_members") === "on",
      commute_mode: String(formData.get("commute_mode")),
      daily_commute_km: Number(formData.get("daily_commute_km")),
      cooking_fuel: String(formData.get("cooking_fuel")),
      indoor_filtration: String(formData.get("indoor_filtration")),
      manual_aqi: manualAqiRaw ? Number(manualAqiRaw) : null,
    };

    const cacheKey = CACHE_PREFIX + JSON.stringify(payload);
    try {
      const cachedRaw = localStorage.getItem(cacheKey);
      if (cachedRaw) {
        const cached = JSON.parse(cachedRaw);
        if (Date.now() - cached.timestamp < CACHE_TTL_MS) {
          statusRegion.textContent = `Loaded cached air quality plan for ${payload.city}.`;
          renderPlan(cached.data);
          return;
        }
      }
    } catch (_) {
      // Ignore storage quota/privacy mode errors
    }

    submitBtn.disabled = true;
    statusRegion.textContent = `Fetching live air quality for ${payload.city} and generating plan...`;

    try {
      const resp = await fetch("/api/plan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });

      const body = await resp.json();
      if (!resp.ok) {
        const msg = Array.isArray(body.detail)
          ? body.detail.map((d) => d.msg || "Invalid input").join("; ")
          : (body.detail || "Unable to generate plan.");
        throw new Error(msg);
      }

      try {
        localStorage.setItem(cacheKey, JSON.stringify({ timestamp: Date.now(), data: body }));
      } catch (_) {}

      statusRegion.textContent = `Plan generated for ${body.air_quality.city_resolved} (AQI ${body.air_quality.aqi}).`;
      renderPlan(body);
    } catch (err) {
      statusRegion.textContent = `Error: ${err.message}`;
    } finally {
      submitBtn.disabled = false;
    }
  });
})();