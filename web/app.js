const state = {
  activeAction: "trend",
  productCode: "AGILE-24-10-01",
  region: "C",
  range: "max",
  granularity: "auto",
  vat: true,
  myDataRange: "all",
  myDataStart: "",
  myDataEnd: "",
  selectedAccount: "",
  txTypeFilter: "ALL",
  lastMyData: null,
  charts: {},
};

const els = {
  productSelect: document.getElementById("product-select"),
  regionSelect: document.getElementById("region-select"),
  granularitySelect: document.getElementById("granularity-select"),
  vatToggle: document.getElementById("vat-toggle"),
  syncBtn: document.getElementById("sync-btn"),
  syncMyDataBtn: document.getElementById("sync-mydata-btn"),
  syncBanner: document.getElementById("sync-banner"),
  cacheSummary: document.getElementById("cache-summary"),
  granularityBadge: document.getElementById("granularity-badge"),
  historySubtitle: document.getElementById("history-subtitle"),
  accountSelect: document.getElementById("account-select"),
  myDataStart: document.getElementById("mydata-start"),
  myDataEnd: document.getElementById("mydata-end"),
  myDataApplyDates: document.getElementById("mydata-apply-dates"),
  viewTrend: document.getElementById("view-trend"),
  viewMyData: document.getElementById("view-my-data"),
};

function getChart(id) {
  if (!state.charts[id]) {
    state.charts[id] = echarts.init(document.getElementById(id));
  }
  return state.charts[id];
}

function resizeVisibleCharts() {
  Object.values(state.charts).forEach((chart) => chart.resize());
}

function activeTariffCode() {
  return `E-1R-${state.productCode}-${state.region}`;
}

function fmtDateShort(iso) {
  if (!iso) return "—";
  return iso.slice(0, 16).replace("T", " ") + " UTC";
}

function fmtGBP(val) {
  const num = Number(val || 0);
  const sign = num < 0 ? "-" : "";
  return `${sign}£${Math.abs(num).toFixed(2)}`;
}

function setBanner(message, isError = false) {
  els.syncBanner.textContent = message;
  els.syncBanner.className = isError ? "sync-banner error" : "sync-banner";
}

async function fetchJSON(url, options = {}) {
  const res = await fetch(url, options);
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const body = await res.json();
      detail = body.detail || detail;
    } catch (_) {}
    throw new Error(detail);
  }
  return res.json();
}

function switchAction(action) {
  state.activeAction = action;
  document.querySelectorAll(".action-card").forEach((card) => {
    card.classList.toggle("active", card.dataset.action === action);
  });

  if (action === "trend") {
    els.viewTrend.classList.remove("hidden");
    els.viewMyData.classList.add("hidden");
    window.location.hash = "trend";
    loadAnalytics().catch((e) => setBanner(e.message, true));
  } else {
    els.viewTrend.classList.add("hidden");
    els.viewMyData.classList.remove("hidden");
    window.location.hash = "my-data";
    loadMyData().catch((e) => setBanner(e.message, true));
  }
  setTimeout(resizeVisibleCharts, 40);
}

async function loadStatus() {
  const status = await fetchJSON("/api/status");
  state.productCode = status.default_product_code;
  state.region = status.region || "C";

  els.productSelect.innerHTML = "";
  for (const preset of status.presets) {
    const opt = document.createElement("option");
    opt.value = preset.product_code;
    opt.textContent = `${preset.product_code} — ${preset.label}`;
    if (preset.product_code === state.productCode) opt.selected = true;
    els.productSelect.appendChild(opt);
  }
  els.regionSelect.value = state.region;

  if (status.startup_sync && status.startup_sync.report) {
    const r = status.startup_sync.report;
    if (r.skipped_api) {
      setBanner(`Loaded from local SQLite cache (${r.total_cached_rows.toLocaleString()} rate slots, 0 API calls)`);
    } else {
      setBanner(
        `Incremental sync (${r.reason}): ${r.api_calls} API calls, +${r.inserted_rows.toLocaleString()} new slots (${r.total_cached_rows.toLocaleString()} total)`
      );
    }
  }
}

// ------------------------------------------------------------------
// VIEW 1: SEE TREND
// ------------------------------------------------------------------

function renderKPIs(analytics) {
  const s = analytics.summary;
  if (!s) {
    document.getElementById("kpi-mean").textContent = "No data";
    return;
  }
  document.getElementById("kpi-mean").textContent = `${s.mean}p / ${s.median}p`;
  document.getElementById("kpi-std").textContent = `Std dev ${s.std}p · ${analytics.count.toLocaleString()} slots (${analytics.days}d)`;

  document.getElementById("kpi-latest").textContent = `${s.latest_rate}p/kWh`;
  document.getElementById("kpi-latest-at").textContent = fmtDateShort(s.latest_at);

  document.getElementById("kpi-minmax").textContent = `${s.min}p / ${s.max}p`;
  document.getElementById("kpi-minmax-at").textContent = `Min ${s.min_at.slice(0, 10)} · Max ${s.max_at.slice(0, 10)}`;

  document.getElementById("kpi-negative").textContent = `${s.negative_hours}h (${s.negative_slots} slots)`;
  document.getElementById("kpi-cheap-pct").textContent = `${s.cheap_pct}% under 10p · ${s.peak_pct}% >= 35p`;

  document.getElementById("kpi-spread").textContent = `${s.p10}p – ${s.p90}p`;
  document.getElementById("kpi-p95").textContent = `P25 ${s.p25}p · P75 ${s.p75}p · P95 ${s.p95}p`;
}

function renderHistoryChart(analytics) {
  const chart = getChart("chart-history");
  const seriesData = analytics.series;
  els.granularityBadge.textContent = `${analytics.granularity.toUpperCase()} · ${analytics.days} days`;

  if (seriesData.mode === "empty") {
    chart.clear();
    return;
  }

  const vatText = analytics.vat_included ? "inc. VAT" : "exc. VAT";
  els.historySubtitle.textContent = `${activeTariffCode()} · ${analytics.count.toLocaleString()} half-hour slots (${vatText})`;

  if (seriesData.mode === "raw") {
    chart.setOption(
      {
        backgroundColor: "transparent",
        tooltip: { trigger: "axis" },
        grid: { left: 52, right: 20, top: 24, bottom: 68 },
        xAxis: { type: "category", data: seriesData.labels, axisLabel: { color: "#94a3b8" } },
        yAxis: {
          type: "value",
          name: "p/kWh",
          nameTextStyle: { color: "#94a3b8" },
          axisLabel: { color: "#94a3b8" },
          splitLine: { lineStyle: { color: "rgba(148,163,184,0.12)" } },
        },
        dataZoom: [
          { type: "inside" },
          { type: "slider", bottom: 10, height: 24, borderColor: "#243154" },
        ],
        visualMap: {
          show: false,
          pieces: [
            { lte: 0, color: "#34d399" },
            { gt: 0, lte: 15, color: "#38bdf8" },
            { gt: 15, lte: 35, color: "#fbbf24" },
            { gt: 35, color: "#fb7185" },
          ],
        },
        series: [
          {
            name: "Unit Rate",
            type: "line",
            step: "end",
            showSymbol: false,
            data: seriesData.values,
            areaStyle: { opacity: 0.14 },
            markLine: {
              silent: true,
              symbol: "none",
              data: [{ yAxis: 0, lineStyle: { color: "#34d399", type: "dashed" } }],
            },
          },
        ],
      },
      true
    );
    return;
  }

  chart.setOption(
    {
      backgroundColor: "transparent",
      tooltip: { trigger: "axis" },
      legend: {
        data: ["Daily/Period Mean", "Min", "Max", "P75", "P25"],
        textStyle: { color: "#cbd5e1" },
        top: 0,
      },
      grid: { left: 52, right: 20, top: 38, bottom: 68 },
      xAxis: { type: "category", data: seriesData.labels, axisLabel: { color: "#94a3b8" } },
      yAxis: {
        type: "value",
        name: "p/kWh",
        nameTextStyle: { color: "#94a3b8" },
        axisLabel: { color: "#94a3b8" },
        splitLine: { lineStyle: { color: "rgba(148,163,184,0.12)" } },
      },
      dataZoom: [
        { type: "inside" },
        { type: "slider", bottom: 10, height: 24, borderColor: "#243154" },
      ],
      series: [
        { name: "Max", type: "line", showSymbol: false, lineStyle: { width: 1, color: "rgba(251, 113, 133, 0.55)" }, data: seriesData.max },
        { name: "P75", type: "line", showSymbol: false, lineStyle: { width: 1, type: "dashed", color: "rgba(251, 191, 36, 0.6)" }, data: seriesData.p75 },
        { name: "Daily/Period Mean", type: "line", showSymbol: false, lineStyle: { width: 2.2, color: "#38bdf8" }, data: seriesData.mean },
        { name: "P25", type: "line", showSymbol: false, lineStyle: { width: 1, type: "dashed", color: "rgba(168, 85, 247, 0.65)" }, data: seriesData.p25 },
        {
          name: "Min",
          type: "line",
          showSymbol: false,
          lineStyle: { width: 1.2, color: "rgba(52, 211, 153, 0.8)" },
          data: seriesData.min,
          markLine: {
            silent: true,
            symbol: "none",
            data: [{ yAxis: 0, lineStyle: { color: "#34d399", type: "dashed" } }],
          },
        },
      ],
    },
    true
  );
}

function renderDiurnalChart(diurnal) {
  const chart = getChart("chart-diurnal");
  chart.setOption(
    {
      backgroundColor: "transparent",
      tooltip: { trigger: "axis" },
      legend: { data: ["Mean", "Median", "P90", "P10"], textStyle: { color: "#cbd5e1" }, top: 0 },
      grid: { left: 46, right: 16, top: 36, bottom: 32 },
      xAxis: { type: "category", data: diurnal.map((d) => d.slot), axisLabel: { color: "#94a3b8", interval: 5 } },
      yAxis: {
        type: "value",
        name: "p/kWh",
        nameTextStyle: { color: "#94a3b8" },
        axisLabel: { color: "#94a3b8" },
        splitLine: { lineStyle: { color: "rgba(148,163,184,0.12)" } },
      },
      series: [
        { name: "P90", type: "line", showSymbol: false, lineStyle: { width: 1.2, type: "dashed", color: "#fb7185" }, data: diurnal.map((d) => d.p90) },
        { name: "Mean", type: "line", showSymbol: false, lineStyle: { width: 2.5, color: "#38bdf8" }, data: diurnal.map((d) => d.mean) },
        { name: "Median", type: "line", showSymbol: false, lineStyle: { width: 2, color: "#a855f7" }, data: diurnal.map((d) => d.median) },
        { name: "P10", type: "line", showSymbol: false, lineStyle: { width: 1.2, type: "dashed", color: "#34d399" }, data: diurnal.map((d) => d.p10) },
      ],
    },
    true
  );
}

function renderMonthlyChart(monthly) {
  const chart = getChart("chart-monthly");
  chart.setOption(
    {
      backgroundColor: "transparent",
      tooltip: { trigger: "axis" },
      legend: { data: ["Mean p/kWh", "Negative Hours"], textStyle: { color: "#cbd5e1" }, top: 0 },
      grid: { left: 46, right: 48, top: 36, bottom: 32 },
      xAxis: { type: "category", data: monthly.map((m) => m.month), axisLabel: { color: "#94a3b8" } },
      yAxis: [
        { type: "value", name: "p/kWh", nameTextStyle: { color: "#94a3b8" }, axisLabel: { color: "#94a3b8" }, splitLine: { lineStyle: { color: "rgba(148,163,184,0.12)" } } },
        { type: "value", name: "Neg hrs", nameTextStyle: { color: "#34d399" }, axisLabel: { color: "#34d399" }, splitLine: { show: false } },
      ],
      series: [
        { name: "Mean p/kWh", type: "bar", itemStyle: { color: "#38bdf8", borderRadius: [4, 4, 0, 0] }, data: monthly.map((m) => m.mean) },
        { name: "Negative Hours", type: "line", yAxisIndex: 1, smooth: true, lineStyle: { width: 2.2, color: "#34d399" }, itemStyle: { color: "#34d399" }, data: monthly.map((m) => m.negative_hours) },
      ],
    },
    true
  );
}

function renderHistogramChart(histogram) {
  const chart = getChart("chart-histogram");
  chart.setOption(
    {
      backgroundColor: "transparent",
      tooltip: {
        trigger: "axis",
        formatter: (params) => {
          const p = params[0];
          const item = histogram[p.dataIndex];
          return `${item.label}<br/>${item.pct}% (${item.count.toLocaleString()} slots)`;
        },
      },
      grid: { left: 46, right: 16, top: 20, bottom: 48 },
      xAxis: { type: "category", data: histogram.map((h) => h.label), axisLabel: { color: "#94a3b8", rotate: 24 } },
      yAxis: { type: "value", name: "% slots", nameTextStyle: { color: "#94a3b8" }, axisLabel: { color: "#94a3b8" }, splitLine: { lineStyle: { color: "rgba(148,163,184,0.12)" } } },
      series: [
        {
          type: "bar",
          data: histogram.map((h, idx) => ({
            value: h.pct,
            itemStyle: {
              color: idx === 0 ? "#34d399" : idx <= 2 ? "#38bdf8" : idx >= 7 ? "#fb7185" : "#818cf8",
              borderRadius: [4, 4, 0, 0],
            },
          })),
        },
      ],
    },
    true
  );
}

function renderDowChart(dow) {
  const chart = getChart("chart-dow");
  chart.setOption(
    {
      backgroundColor: "transparent",
      tooltip: { trigger: "axis" },
      legend: { data: ["Mean", "Median"], textStyle: { color: "#cbd5e1" }, top: 0 },
      grid: { left: 46, right: 16, top: 36, bottom: 28 },
      xAxis: { type: "category", data: dow.map((d) => d.day), axisLabel: { color: "#94a3b8" } },
      yAxis: { type: "value", name: "p/kWh", nameTextStyle: { color: "#94a3b8" }, axisLabel: { color: "#94a3b8" }, splitLine: { lineStyle: { color: "rgba(148,163,184,0.12)" } } },
      series: [
        { name: "Mean", type: "bar", itemStyle: { color: "#38bdf8", borderRadius: [4, 4, 0, 0] }, data: dow.map((d) => d.mean) },
        { name: "Median", type: "bar", itemStyle: { color: "#a855f7", borderRadius: [4, 4, 0, 0] }, data: dow.map((d) => d.median) },
      ],
    },
    true
  );
}

function renderWindows(windows) {
  const container = document.getElementById("windows-container");
  const makeTable = (title, items) => {
    if (!items || !items.length) return "";
    const rows = items
      .map(
        (w) => `
      <tr>
        <td>${w.hours}h block</td>
        <td>${w.start} → ${w.last_slot_start} (+30m)</td>
        <td class="${w.mean_p_kwh <= 0 ? "val-neg" : ""}">${w.mean_p_kwh}p/kWh</td>
      </tr>`
      )
      .join("");
    return `
      <div>
        <h3 class="mini-title">${title}</h3>
        <table class="data-table">
          <thead><tr><th>Duration</th><th>Window</th><th>Avg Rate</th></tr></thead>
          <tbody>${rows}</tbody>
        </table>
      </div>`;
  };

  container.innerHTML =
    makeTable("Historical Average Day", windows.average_day) +
    makeTable("Latest 48 Hours", windows.recent_48h);
}

function renderExtremes(lowest, highest) {
  const container = document.getElementById("extremes-container");
  const makeList = (title, items, cls) => {
    const rows = (items || [])
      .slice(0, 8)
      .map(
        (item) => `
      <tr>
        <td>${item.local_time}</td>
        <td class="${cls}">${item.value}p</td>
      </tr>`
      )
      .join("");
    return `
      <div>
        <h3 class="mini-title">${title}</h3>
        <table class="data-table">
          <thead><tr><th>UK Time</th><th>Rate</th></tr></thead>
          <tbody>${rows}</tbody>
        </table>
      </div>`;
  };

  container.innerHTML =
    makeList("Lowest Prices", lowest, "val-neg") +
    makeList("Highest Spikes", highest, "val-peak");
}

async function loadAnalytics() {
  const params = new URLSearchParams({
    product_code: state.productCode,
    tariff_code: activeTariffCode(),
    range: state.range,
    granularity: state.granularity,
    vat: String(state.vat),
  });
  const payload = await fetchJSON(`/api/analytics?${params.toString()}`);

  const sync = payload.sync_state;
  if (sync) {
    els.cacheSummary.textContent = `${sync.tariff_code} · ${sync.total_rows.toLocaleString()} cached rate slots (${sync.earliest_valid_from?.slice(0, 10)} → ${sync.latest_valid_to?.slice(0, 10)})`;
  } else {
    els.cacheSummary.textContent = `${payload.tariff_code} · not cached yet`;
  }

  if (payload.last_sync) {
    const r = payload.last_sync;
    setBanner(`Initial fetch complete: ${r.api_calls} API calls, ${r.total_cached_rows.toLocaleString()} slots cached locally`);
  }

  const a = payload.analytics;
  renderKPIs(a);
  renderHistoryChart(a);
  renderDiurnalChart(a.diurnal);
  renderMonthlyChart(a.monthly);
  renderHistogramChart(a.histogram);
  renderDowChart(a.day_of_week);
  renderWindows(a.cheapest_windows);
  renderExtremes(a.lowest_slots, a.highest_slots);
}

async function handleSyncRates() {
  els.syncBtn.disabled = true;
  els.syncBtn.textContent = "Syncing…";
  setBanner("Checking local cache and fetching only missing rate intervals…");
  try {
    const report = await fetchJSON("/api/sync", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        product_code: state.productCode,
        tariff_code: activeTariffCode(),
        lookback_years: 3,
        force_refresh: true,
      }),
    });
    setBanner(
      `Rates sync (${report.reason}): ${report.api_calls} API calls, +${report.inserted_rows.toLocaleString()} new slots (${report.total_cached_rows.toLocaleString()} retained locally)`
    );
    await loadAnalytics();
  } catch (err) {
    setBanner(`Sync failed: ${err.message}`, true);
  } finally {
    els.syncBtn.disabled = false;
    els.syncBtn.textContent = "Sync Missing Rates";
  }
}

// ------------------------------------------------------------------
// VIEW 2: MY DATA
// ------------------------------------------------------------------

function renderMyDataMeta(profile) {
  const strip = document.getElementById("account-meta-strip");
  if (!profile) {
    strip.innerHTML = "<span>No account data cached yet. Configure OCTOPUS_API_KEY in .env and click Sync My Data.</span>";
    return;
  }
  const activeAgr = (profile.agreements || []).find((a) => !a.valid_to) || (profile.agreements || [])[0];
  const meter = (profile.meters || [])[0];
  const activeSched = (profile.payment_schedules || []).find((s) => !s.validTo) || (profile.payment_schedules || [])[0];

  const tariffHtml = activeAgr
    ? `<div class="meta-item"><span class="meta-label">Tariff:</span><strong>${activeAgr.display_name || activeAgr.tariff_code}</strong> <span class="badge">${activeAgr.tariff_code}</span> (${Number(activeAgr.standing_charge || 0).toFixed(2)}p/day)</div>`
    : "";
  const meterHtml = meter
    ? `<div class="meta-item"><span class="meta-label">Meter:</span><strong>${meter.serial_number}</strong> (${meter.make_and_type || meter.meter_type || meter.fuel_type})</div>`
    : "";
  const schedHtml = activeSched
    ? `<div class="meta-item"><span class="meta-label">Payment Method:</span><strong>${activeSched.scheduleType} (${activeSched.paymentFrequency})</strong></div>`
    : "";

  strip.innerHTML = `
    <div class="meta-item"><span class="meta-label">Account:</span><strong>${profile.account_number}</strong> <span class="badge">${profile.status}</span></div>
    <div class="meta-item"><span class="meta-label">Postcode:</span><strong>${profile.postcode || "—"}</strong></div>
    ${tariffHtml}
    ${meterHtml}
    ${schedHtml}
  `;
}

function renderMyDataKPIs(data) {
  const s = data.summary;
  if (!s) return;
  const bal = s.balance_gbp;
  const balLabel = bal < 0 ? `${fmtGBP(bal)} (Debit)` : bal > 0 ? `${fmtGBP(bal)} (Credit)` : `${fmtGBP(0)} (Settled)`;
  document.getElementById("my-kpi-balance").textContent = balLabel;
  document.getElementById("my-kpi-status").textContent = `Account created ${data.profile.created_at?.slice(0, 10) || "—"} · ${s.bills_count} statements`;

  document.getElementById("my-kpi-charged").textContent = fmtGBP(s.total_charged_gbp);
  document.getElementById("my-kpi-avg-cost").textContent = `Avg ${fmtGBP(s.avg_monthly_cost_gbp)}/mo · ${fmtGBP(s.avg_daily_cost_gbp)}/day`;

  document.getElementById("my-kpi-paid").textContent = fmtGBP(s.total_paid_gbp);
  document.getElementById("my-kpi-credits").textContent = `${fmtGBP(s.total_credited_gbp)} credits · ${s.transactions_count} ledger items`;

  document.getElementById("my-kpi-kwh").textContent = `${s.total_kwh_used.toLocaleString()} kWh`;
  document.getElementById("my-kpi-readings-count").textContent = `${s.readings_count} readings (${s.customer_readings} customer, ${s.estimated_readings} est.)`;
}

function renderMyMonthlyChart(monthly) {
  const chart = getChart("chart-my-monthly");
  chart.setOption(
    {
      backgroundColor: "transparent",
      tooltip: { trigger: "axis" },
      legend: { data: ["Charges (£)", "Payments (£)", "Credits (£)"], textStyle: { color: "#cbd5e1" }, top: 0 },
      grid: { left: 54, right: 20, top: 36, bottom: 32 },
      xAxis: { type: "category", data: monthly.map((m) => m.month), axisLabel: { color: "#94a3b8" } },
      yAxis: {
        type: "value",
        name: "£",
        nameTextStyle: { color: "#94a3b8" },
        axisLabel: { color: "#94a3b8" },
        splitLine: { lineStyle: { color: "rgba(148,163,184,0.12)" } },
      },
      series: [
        { name: "Charges (£)", type: "bar", itemStyle: { color: "#fbbf24", borderRadius: [4, 4, 0, 0] }, data: monthly.map((m) => m.charges_gbp) },
        { name: "Payments (£)", type: "bar", itemStyle: { color: "#34d399", borderRadius: [4, 4, 0, 0] }, data: monthly.map((m) => m.payments_gbp) },
        { name: "Credits (£)", type: "bar", itemStyle: { color: "#38bdf8", borderRadius: [4, 4, 0, 0] }, data: monthly.map((m) => m.credits_gbp) },
      ],
    },
    true
  );
}

function renderMyBillsChart(statements) {
  const chart = getChart("chart-my-bills");
  const ordered = [...statements].reverse();
  chart.setOption(
    {
      backgroundColor: "transparent",
      tooltip: { trigger: "axis" },
      legend: { data: ["Statement Gross (£)", "Daily Cost (£/day)"], textStyle: { color: "#cbd5e1" }, top: 0 },
      grid: { left: 50, right: 50, top: 36, bottom: 42 },
      xAxis: { type: "category", data: ordered.map((b) => b.to_date || b.issued_date), axisLabel: { color: "#94a3b8", rotate: 20 } },
      yAxis: [
        { type: "value", name: "£", nameTextStyle: { color: "#94a3b8" }, axisLabel: { color: "#94a3b8" }, splitLine: { lineStyle: { color: "rgba(148,163,184,0.12)" } } },
        { type: "value", name: "£/day", nameTextStyle: { color: "#a855f7" }, axisLabel: { color: "#a855f7" }, splitLine: { show: false } },
      ],
      series: [
        { name: "Statement Gross (£)", type: "bar", itemStyle: { color: "#38bdf8", borderRadius: [4, 4, 0, 0] }, data: ordered.map((b) => b.gross_gbp) },
        { name: "Daily Cost (£/day)", type: "line", yAxisIndex: 1, smooth: true, lineStyle: { width: 2.2, color: "#a855f7" }, itemStyle: { color: "#a855f7" }, data: ordered.map((b) => b.daily_cost_gbp) },
      ],
    },
    true
  );
}

function renderMyUsageChart(intervals) {
  const chart = getChart("chart-my-usage");
  chart.setOption(
    {
      backgroundColor: "transparent",
      tooltip: {
        trigger: "axis",
        formatter: (params) => {
          const idx = params[0].dataIndex;
          const item = intervals[idx];
          return `${item.label} (${item.days}d)<br/>Total: ${item.total_kwh} kWh<br/>Avg: ${item.kwh_per_day} kWh/day<br/>Source: ${item.source}`;
        },
      },
      grid: { left: 50, right: 20, top: 24, bottom: 42 },
      xAxis: { type: "category", data: intervals.map((u) => u.to_at.slice(0, 10)), axisLabel: { color: "#94a3b8", rotate: 20 } },
      yAxis: {
        type: "value",
        name: "kWh/day",
        nameTextStyle: { color: "#94a3b8" },
        axisLabel: { color: "#94a3b8" },
        splitLine: { lineStyle: { color: "rgba(148,163,184,0.12)" } },
      },
      series: [
        {
          name: "kWh/day",
          type: "bar",
          data: intervals.map((u) => ({
            value: u.kwh_per_day,
            itemStyle: {
              color: u.source === "CUSTOMER" ? "#34d399" : "#818cf8",
              borderRadius: [4, 4, 0, 0],
            },
          })),
        },
      ],
    },
    true
  );
}

function renderMyBillsTable(statements) {
  const el = document.getElementById("my-bills-table");
  if (!statements.length) {
    el.innerHTML = "<p class='subtitle'>No statements in selected timeframe.</p>";
    return;
  }
  const rows = statements
    .map(
      (b) => `
    <tr>
      <td>${b.from_date || "—"} → ${b.to_date || "—"}</td>
      <td>${b.days}d</td>
      <td>${fmtGBP(b.gross_gbp)}</td>
      <td>${fmtGBP(b.tax_gbp)}</td>
      <td>${fmtGBP(b.daily_cost_gbp)}/d</td>
      <td>${fmtGBP(b.closing_gbp)}</td>
    </tr>`
    )
    .join("");
  el.innerHTML = `
    <table class="data-table">
      <thead><tr><th>Period</th><th>Days</th><th>Gross</th><th>VAT</th><th>Daily Avg</th><th>Closing Bal</th></tr></thead>
      <tbody>${rows}</tbody>
    </table>`;
}

function renderMyReadingsTable(readings) {
  const el = document.getElementById("my-readings-table");
  if (!readings.length) {
    el.innerHTML = "<p class='subtitle'>No meter readings in selected timeframe.</p>";
    return;
  }
  const rows = readings
    .map((r) => {
      const regText = (r.registers || []).map((v, i) => `R${i + 1}: ${v.toLocaleString()}`).join(" · ");
      const cls = r.source === "CUSTOMER" ? "tag-payment" : "tag-credit";
      return `
      <tr>
        <td>${r.read_at.slice(0, 10)}</td>
        <td><span class="tag ${cls}">${r.source}</span></td>
        <td>${regText}</td>
        <td><strong>${r.total_register.toLocaleString()}</strong></td>
      </tr>`;
    })
    .join("");
  el.innerHTML = `
    <table class="data-table">
      <thead><tr><th>Read Date</th><th>Source</th><th>Registers</th><th>Total</th></tr></thead>
      <tbody>${rows}</tbody>
    </table>`;
}

function renderMyTransactionsTable(transactions) {
  const el = document.getElementById("my-transactions-table");
  const filtered =
    state.txTypeFilter === "ALL"
      ? transactions
      : transactions.filter((t) => t.tx_type === state.txTypeFilter);

  if (!filtered.length) {
    el.innerHTML = "<p class='subtitle'>No transactions matching filter.</p>";
    return;
  }
  const rows = filtered
    .map((t) => {
      const tagCls =
        t.tx_type === "Payment"
          ? "tag-payment"
          : t.tx_type === "Charge"
          ? "tag-charge"
          : "tag-credit";
      return `
      <tr>
        <td>${t.posted_date}</td>
        <td><span class="tag ${tagCls}">${t.tx_type}</span></td>
        <td>${t.title}${t.is_reversed ? " (Reversed)" : ""}</td>
        <td>${fmtGBP(t.net_gbp)}</td>
        <td>${fmtGBP(t.tax_gbp)}</td>
        <td><strong>${fmtGBP(t.gross_gbp)}</strong></td>
      </tr>`;
    })
    .join("");
  el.innerHTML = `
    <table class="data-table">
      <thead><tr><th>Date</th><th>Type</th><th>Description</th><th>Net</th><th>VAT</th><th>Gross</th></tr></thead>
      <tbody>${rows}</tbody>
    </table>`;
}

async function loadMyData() {
  const params = new URLSearchParams({
    range: state.myDataRange,
  });
  if (state.selectedAccount) params.set("account_number", state.selectedAccount);
  if (state.myDataStart) params.set("start", state.myDataStart);
  if (state.myDataEnd) params.set("end", state.myDataEnd);

  const payload = await fetchJSON(`/api/my-data?${params.toString()}`);
  state.lastMyData = payload;

  els.accountSelect.innerHTML = "";
  for (const acct of payload.accounts || []) {
    const opt = document.createElement("option");
    opt.value = acct;
    opt.textContent = acct;
    if (acct === payload.account_number) opt.selected = true;
    els.accountSelect.appendChild(opt);
  }
  state.selectedAccount = payload.account_number || "";

  if (payload.last_sync) {
    const r = payload.last_sync;
    setBanner(
      `Account sync complete: ${r.total_transactions} transactions, ${r.total_bills} statements, ${r.total_readings} readings cached locally`
    );
  }

  const d = payload.data;
  renderMyDataMeta(d.profile);
  renderMyDataKPIs(d);
  renderMyMonthlyChart(d.monthly_financials || []);
  renderMyBillsChart(d.statements || []);
  renderMyUsageChart(d.usage_intervals || []);
  renderMyBillsTable(d.statements || []);
  renderMyReadingsTable(d.readings || []);
  renderMyTransactionsTable(d.transactions || []);
}

async function handleSyncMyData() {
  els.syncMyDataBtn.disabled = true;
  els.syncMyDataBtn.textContent = "Syncing…";
  setBanner("Incrementally syncing account statements, payments, and meter readings…");
  try {
    const report = await fetchJSON("/api/my-data/sync", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ force_full: false }),
    });
    setBanner(
      `My Data sync (${report.api_calls} GraphQL calls): +${report.new_transactions} tx, +${report.new_bills} bills, +${report.new_readings} readings`
    );
    await loadMyData();
  } catch (err) {
    setBanner(`My Data sync failed: ${err.message}`, true);
  } finally {
    els.syncMyDataBtn.disabled = false;
    els.syncMyDataBtn.textContent = "Sync My Data";
  }
}

function bindEvents() {
  document.querySelectorAll(".action-card").forEach((card) => {
    card.addEventListener("click", () => switchAction(card.dataset.action));
  });

  els.productSelect.addEventListener("change", () => {
    state.productCode = els.productSelect.value;
    loadAnalytics().catch((e) => setBanner(e.message, true));
  });

  els.regionSelect.addEventListener("change", () => {
    state.region = els.regionSelect.value;
    loadAnalytics().catch((e) => setBanner(e.message, true));
  });

  els.granularitySelect.addEventListener("change", () => {
    state.granularity = els.granularitySelect.value;
    loadAnalytics().catch((e) => setBanner(e.message, true));
  });

  els.vatToggle.addEventListener("click", () => {
    state.vat = !state.vat;
    els.vatToggle.classList.toggle("active", state.vat);
    els.vatToggle.textContent = state.vat ? "Inc. VAT" : "Exc. VAT";
    loadAnalytics().catch((e) => setBanner(e.message, true));
  });

  document.querySelectorAll(".range-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".range-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.range = btn.dataset.range;
      loadAnalytics().catch((e) => setBanner(e.message, true));
    });
  });

  els.syncBtn.addEventListener("click", handleSyncRates);

  // My Data bindings
  els.accountSelect.addEventListener("change", () => {
    state.selectedAccount = els.accountSelect.value;
    loadMyData().catch((e) => setBanner(e.message, true));
  });

  document.querySelectorAll(".mydata-range-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".mydata-range-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.myDataRange = btn.dataset.range;
      state.myDataStart = "";
      state.myDataEnd = "";
      els.myDataStart.value = "";
      els.myDataEnd.value = "";
      loadMyData().catch((e) => setBanner(e.message, true));
    });
  });

  els.myDataApplyDates.addEventListener("click", () => {
    state.myDataStart = els.myDataStart.value;
    state.myDataEnd = els.myDataEnd.value;
    if (state.myDataStart || state.myDataEnd) {
      document.querySelectorAll(".mydata-range-btn").forEach((b) => b.classList.remove("active"));
      state.myDataRange = "custom";
    }
    loadMyData().catch((e) => setBanner(e.message, true));
  });

  document.querySelectorAll(".tx-filter-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tx-filter-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.txTypeFilter = btn.dataset.type;
      if (state.lastMyData) {
        renderMyTransactionsTable(state.lastMyData.data.transactions || []);
      }
    });
  });

  els.syncMyDataBtn.addEventListener("click", handleSyncMyData);

  window.addEventListener("resize", resizeVisibleCharts);
}

async function init() {
  bindEvents();
  try {
    await loadStatus();
    if (window.location.hash === "#my-data") {
      switchAction("my-data");
    } else {
      await loadAnalytics();
    }
  } catch (err) {
    setBanner(`Failed to initialize: ${err.message}`, true);
  }
}

init();
