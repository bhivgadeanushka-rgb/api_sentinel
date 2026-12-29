"use strict";

const REFRESH_MS = 10_000;
const API_KEY_STORAGE = "api_sentinel_api_key";

const state = {
  monitors: [],
  incidents: [],
  selectedMonitorId: null,
  chart: null,
  refreshTimer: null,
};

function el(id) {
  return document.getElementById(id);
}

function getApiKey() {
  return el("apiKeyInput").value.trim();
}

function showError(message) {
  const box = el("globalError");
  box.textContent = message;
  box.classList.remove("hidden");
  el("globalNotice").classList.add("hidden");
}

function showNotice(message) {
  const box = el("globalNotice");
  box.textContent = message;
  box.classList.remove("hidden");
  el("globalError").classList.add("hidden");
  window.setTimeout(() => box.classList.add("hidden"), 4500);
}

function clearError() {
  el("globalError").classList.add("hidden");
}

function formatTime(isoValue) {
  if (!isoValue) return "—";
  const date = new Date(isoValue);
  if (Number.isNaN(date.getTime())) return String(isoValue);
  return date.toLocaleString();
}

function formatShortTime(isoValue) {
  if (!isoValue) return "";
  const date = new Date(isoValue);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

function formatLatency(value) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) {
    return "—";
  }
  return `${Number(value).toFixed(1)} ms`;
}

function isSafeHttpUrl(rawUrl) {
  try {
    const parsed = new URL(rawUrl);
    return parsed.protocol === "http:" || parsed.protocol === "https:";
  } catch {
    return false;
  }
}

function createBadge(text, variant) {
  const span = document.createElement("span");
  span.className = `badge ${variant}`;
  span.textContent = text;
  return span;
}

async function fetchJson(url, options = {}) {
  const res = await fetch(url, options);
  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const body = await res.json();
      if (body && typeof body.detail === "string") {
        detail = body.detail;
      }
    } catch {
      // keep default message
    }
    throw new Error(detail);
  }
  return res.json();
}

function renderSummary() {
  const total = state.monitors.length;
  const up = state.monitors.filter((m) => m.status === "up").length;
  const down = state.monitors.filter((m) => m.status === "down").length;
  const openIncidents = state.incidents.filter((i) => !i.ended_at).length;

  el("totalCount").textContent = String(total);
  el("upCount").textContent = String(up);
  el("downCount").textContent = String(down);
  el("openIncidentsCount").textContent = String(openIncidents);
}

function renderMonitors() {
  const empty = el("monitorsEmpty");
  const wrap = el("monitorsTableWrap");
  const tbody = el("monitorsTableBody");
  tbody.textContent = "";

  if (state.monitors.length === 0) {
    empty.classList.remove("hidden");
    wrap.classList.add("hidden");
    return;
  }

  empty.classList.add("hidden");
  wrap.classList.remove("hidden");

  for (const m of state.monitors) {
    const tr = document.createElement("tr");
    if (m.id === state.selectedMonitorId) {
      tr.classList.add("selected-row");
    }

    // Name cell
    const nameTd = document.createElement("td");
    nameTd.textContent = m.name;
    if (m.has_open_incident) {
      const incSpace = document.createTextNode(" ");
      nameTd.appendChild(incSpace);
      nameTd.appendChild(createBadge("Incident", "badge-down"));
    }
    tr.appendChild(nameTd);

    // URL cell (escaped text, link only for http/https)
    const urlTd = document.createElement("td");
    urlTd.className = "url-cell";
    urlTd.title = m.url;
    if (isSafeHttpUrl(m.url)) {
      const link = document.createElement("a");
      link.href = m.url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = m.url;
      urlTd.appendChild(link);
    } else {
      urlTd.textContent = m.url;
    }
    tr.appendChild(urlTd);

    // Status cell
    const statusTd = document.createElement("td");
    if (m.status === "up") {
      statusTd.appendChild(createBadge("Up", "badge-up"));
    } else if (m.status === "down") {
      statusTd.appendChild(createBadge("Down", "badge-down"));
    } else {
      statusTd.appendChild(createBadge("Pending", "badge-neutral"));
    }
    tr.appendChild(statusTd);

    // HTTP code
    const codeTd = document.createElement("td");
    codeTd.className = "mono";
    codeTd.textContent = m.last_status_code !== null && m.last_status_code !== undefined
      ? String(m.last_status_code)
      : "—";
    tr.appendChild(codeTd);

    // Latency
    const latTd = document.createElement("td");
    latTd.className = "mono";
    latTd.textContent = formatLatency(m.last_latency_ms);
    tr.appendChild(latTd);

    // Interval
    const intTd = document.createElement("td");
    intTd.className = "mono";
    intTd.textContent = `${m.interval_s}s`;
    tr.appendChild(intTd);

    // Actions
    const actionsTd = document.createElement("td");
    actionsTd.className = "actions-cell";

    const inspectBtn = document.createElement("button");
    inspectBtn.type = "button";
    inspectBtn.className = "btn btn-secondary btn-sm";
    inspectBtn.textContent = "Inspect";
    inspectBtn.addEventListener("click", () => {
      state.selectedMonitorId = m.id;
      renderMonitors();
      void loadSelectedMonitorDetails();
    });

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn btn-danger btn-sm";
    delBtn.textContent = "Delete";
    delBtn.addEventListener("click", () => {
      void handleDeleteMonitor(m);
    });

    actionsTd.appendChild(inspectBtn);
    actionsTd.appendChild(delBtn);
    tr.appendChild(actionsTd);

    tbody.appendChild(tr);
  }
}

function renderIncidents() {
  const empty = el("incidentsEmpty");
  const wrap = el("incidentsTableWrap");
  const tbody = el("incidentsTableBody");
  el("incidentsCountLabel").textContent = `${state.incidents.length} total`;
  tbody.textContent = "";

  if (state.incidents.length === 0) {
    empty.classList.remove("hidden");
    wrap.classList.add("hidden");
    return;
  }

  empty.classList.add("hidden");
  wrap.classList.remove("hidden");

  for (const inc of state.incidents) {
    const tr = document.createElement("tr");

    const monitorTd = document.createElement("td");
    monitorTd.textContent = inc.monitor_name;
    tr.appendChild(monitorTd);

    const statusTd = document.createElement("td");
    if (!inc.ended_at) {
      statusTd.appendChild(createBadge("Open", "badge-down"));
    } else {
      statusTd.appendChild(createBadge("Resolved", "badge-up"));
    }
    tr.appendChild(statusTd);

    const startedTd = document.createElement("td");
    startedTd.className = "mono";
    startedTd.textContent = formatTime(inc.started_at);
    tr.appendChild(startedTd);

    const endedTd = document.createElement("td");
    endedTd.className = "mono";
    endedTd.textContent = inc.ended_at ? formatTime(inc.ended_at) : "Ongoing";
    tr.appendChild(endedTd);

    const reasonTd = document.createElement("td");
    reasonTd.textContent = inc.reason;
    tr.appendChild(reasonTd);

    tbody.appendChild(tr);
  }
}

function renderAnomaly(anomaly) {
  const badge = el("anomalyBadge");
  const message = el("anomalyMessage");

  if (!anomaly) {
    badge.className = "badge badge-neutral";
    badge.textContent = "No monitor selected";
    message.textContent = "";
    return;
  }

  if (anomaly.status === "anomaly") {
    badge.className = "badge badge-down";
    badge.textContent = "Anomaly Detected";
  } else if (anomaly.status === "normal") {
    badge.className = "badge badge-up";
    badge.textContent = "Normal";
  } else {
    badge.className = "badge badge-warn";
    badge.textContent = "Not enough data";
  }

  message.textContent = anomaly.message || "";
}

function renderChart(checks) {
  const chartEmpty = el("chartEmpty");
  const chartWrap = el("chartWrap");

  // Checks arrive newest-first; chart displays oldest -> newest left to right.
  const ordered = [...checks].reverse();

  if (ordered.length === 0) {
    chartEmpty.classList.remove("hidden");
    chartWrap.classList.add("hidden");
    if (state.chart) {
      state.chart.destroy();
      state.chart = null;
    }
    return;
  }

  chartEmpty.classList.add("hidden");
  chartWrap.classList.remove("hidden");

  if (typeof window.Chart === "undefined") {
    chartEmpty.classList.remove("hidden");
    chartEmpty.textContent = "Chart.js failed to load from CDN. Refresh or check your connection.";
    chartWrap.classList.add("hidden");
    return;
  }

  const labels = ordered.map((c) => formatShortTime(c.checked_at));
  const dataPoints = ordered.map((c) => (c.latency_ms !== null ? Number(c.latency_ms) : null));
  const pointColors = ordered.map((c) => (c.ok ? "#22c55e" : "#ef4444"));

  const ctx = el("latencyChart").getContext("2d");

  if (state.chart) {
    state.chart.data.labels = labels;
    state.chart.data.datasets[0].data = dataPoints;
    state.chart.data.datasets[0].pointBackgroundColor = pointColors;
    state.chart.data.datasets[0].pointBorderColor = pointColors;
    state.chart.update();
    return;
  }

  state.chart = new window.Chart(ctx, {
    type: "line",
    data: {
      labels,
      datasets: [
        {
          label: "Latency (ms)",
          data: dataPoints,
          borderColor: "#38bdf8",
          backgroundColor: "rgba(56, 189, 248, 0.14)",
          borderWidth: 2,
          tension: 0.25,
          fill: true,
          pointRadius: 4,
          pointHoverRadius: 6,
          pointBackgroundColor: pointColors,
          pointBorderColor: pointColors,
        },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      animation: { duration: 250 },
      scales: {
        x: {
          ticks: { color: "#94a3b8", maxRotation: 45, autoSkip: true, maxTicksLimit: 12 },
          grid: { color: "rgba(148, 163, 184, 0.12)" },
        },
        y: {
          beginAtZero: true,
          ticks: { color: "#94a3b8" },
          grid: { color: "rgba(148, 163, 184, 0.12)" },
          title: { display: true, text: "ms", color: "#94a3b8" },
        },
      },
      plugins: {
        legend: {
          labels: { color: "#e5ecf6" },
        },
        tooltip: {
          callbacks: {
            afterLabel(item) {
              const check = ordered[item.dataIndex];
              if (!check) return "";
              return check.ok ? "Status: OK" : `Status: FAIL (${check.error || "error"})`;
            },
          },
        },
      },
    },
  });
}

async function loadSelectedMonitorDetails() {
  const monitor = state.monitors.find((m) => m.id === state.selectedMonitorId);
  if (!monitor) {
    el("detailTitle").textContent = "Latency & Anomaly Detection";
    el("detailSubtitle").textContent = "Select a monitor to inspect its latency history.";
    renderAnomaly(null);
    renderChart([]);
    return;
  }

  el("detailTitle").textContent = monitor.name;
  el("detailSubtitle").textContent = monitor.url;

  try {
    const [checks, anomaly] = await Promise.all([
      fetchJson(`/monitors/${monitor.id}/checks?limit=60`),
      fetchJson(`/monitors/${monitor.id}/anomaly`),
    ]);
    renderAnomaly(anomaly);
    renderChart(checks);
  } catch (err) {
    showError(`Failed to load monitor details: ${err.message}`);
  }
}

async function loadFlakyMode() {
  try {
    const data = await fetchJson("/flaky/mode");
    const badge = el("flakyModeBadge");
    badge.textContent = `mode: ${data.mode}`;
    if (data.mode === "ok") badge.className = "badge badge-up";
    else if (data.mode === "fail") badge.className = "badge badge-down";
    else if (data.mode === "slow") badge.className = "badge badge-warn";
    else badge.className = "badge badge-neutral";
  } catch {
    // Non-fatal
  }
}

async function refreshAll() {
  try {
    const [monitors, incidents] = await Promise.all([
      fetchJson("/monitors"),
      fetchJson("/incidents?limit=100"),
    ]);

    clearError();
    state.monitors = monitors;
    state.incidents = incidents;

    if (
      state.selectedMonitorId === null ||
      !state.monitors.some((m) => m.id === state.selectedMonitorId)
    ) {
      state.selectedMonitorId = state.monitors.length > 0 ? state.monitors[0].id : null;
    }

    renderSummary();
    renderMonitors();
    renderIncidents();
    await Promise.all([loadSelectedMonitorDetails(), loadFlakyMode()]);

    el("lastUpdated").textContent = `Updated ${new Date().toLocaleTimeString()}`;
  } catch (err) {
    showError(`Could not load dashboard data: ${err.message}`);
  }
}

async function handleAddMonitor(event) {
  event.preventDefault();
  const apiKey = getApiKey();
  if (!apiKey) {
    showError("Enter your API key in the top bar before adding a monitor.");
    el("apiKeyInput").focus();
    return;
  }

  const payload = {
    name: el("monitorName").value.trim(),
    url: el("monitorUrl").value.trim(),
    interval_s: Number(el("monitorInterval").value),
    expected_status: Number(el("monitorStatus").value),
    timeout_s: Number(el("monitorTimeout").value),
    max_latency_ms: Number(el("monitorMaxLatency").value),
  };

  const btn = el("addMonitorBtn");
  btn.disabled = true;
  try {
    const created = await fetchJson("/monitors", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "x-api-key": apiKey,
      },
      body: JSON.stringify(payload),
    });
    state.selectedMonitorId = created.id;
    el("addMonitorForm").reset();
    el("monitorInterval").value = "30";
    el("monitorStatus").value = "200";
    el("monitorTimeout").value = "5";
    el("monitorMaxLatency").value = "2000";
    showNotice(`Monitor "${created.name}" added. First check will run shortly.`);
    await refreshAll();
  } catch (err) {
    showError(`Could not add monitor: ${err.message}`);
  } finally {
    btn.disabled = false;
  }
}

async function handleDeleteMonitor(monitor) {
  const apiKey = getApiKey();
  if (!apiKey) {
    showError("Enter your API key in the top bar before deleting a monitor.");
    el("apiKeyInput").focus();
    return;
  }

  if (!window.confirm(`Delete monitor "${monitor.name}" and all its checks and incidents?`)) {
    return;
  }

  try {
    await fetchJson(`/monitors/${monitor.id}`, {
      method: "DELETE",
      headers: { "x-api-key": apiKey },
    });
    showNotice(`Deleted monitor "${monitor.name}".`);
    if (state.selectedMonitorId === monitor.id) {
      state.selectedMonitorId = null;
    }
    await refreshAll();
  } catch (err) {
    showError(`Could not delete monitor: ${err.message}`);
  }
}

async function handleSetFlakyMode(mode) {
  const apiKey = getApiKey();
  if (!apiKey) {
    showError("Enter your API key in the top bar before switching /flaky mode.");
    el("apiKeyInput").focus();
    return;
  }

  try {
    const data = await fetchJson("/flaky/mode", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "x-api-key": apiKey,
      },
      body: JSON.stringify({ mode }),
    });
    showNotice(`/flaky switched to "${data.mode}" mode.`);
    await loadFlakyMode();
  } catch (err) {
    showError(`Could not switch /flaky mode: ${err.message}`);
  }
}

function init() {
  const savedKey = sessionStorage.getItem(API_KEY_STORAGE);
  if (savedKey) {
    el("apiKeyInput").value = savedKey;
  }

  el("apiKeyInput").addEventListener("input", () => {
    sessionStorage.setItem(API_KEY_STORAGE, getApiKey());
  });

  el("refreshBtn").addEventListener("click", () => {
    void refreshAll();
  });

  el("fillFlakyBtn").addEventListener("click", () => {
    el("monitorName").value = "Demo Flaky API";
    el("monitorUrl").value = `${window.location.origin}/flaky`;
    el("monitorInterval").value = "10";
    el("monitorMaxLatency").value = "1000";
  });

  el("addMonitorForm").addEventListener("submit", (e) => {
    void handleAddMonitor(e);
  });

  for (const btn of document.querySelectorAll(".flaky-btn")) {
    btn.addEventListener("click", () => {
      void handleSetFlakyMode(btn.dataset.mode);
    });
  }

  void refreshAll();
  state.refreshTimer = window.setInterval(() => {
    void refreshAll();
  }, REFRESH_MS);
}

document.addEventListener("DOMContentLoaded", init);
