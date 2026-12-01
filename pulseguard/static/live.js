// Live monitor page: asks the Python server for one second of data at a time,
// draws the ECG and shows what the rules and the AI found.
const $ = (id) => document.getElementById(id);
const canvas = $("ecg");
const ctx = canvas.getContext("2d");
const WINDOW = 5 * 125; // 5 s on screen, 125 points per second
let trace = [];
let running = false;
let timer = null;
let lastAlerts = "";
let checking = false;
let position = null;

function draw() {
  const { width: w, height: h } = canvas;
  ctx.fillStyle = "#1b0709";
  ctx.fillRect(0, 0, w, h);
  ctx.strokeStyle = "#3d121a";
  ctx.lineWidth = 1;
  for (let x = 0; x < w; x += w / 25) { ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, h); ctx.stroke(); }
  for (let y = 0; y < h; y += h / 8) { ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(w, y); ctx.stroke(); }
  ctx.strokeStyle = "#ff8a92";
  ctx.lineWidth = 2;
  ctx.beginPath();
  trace.forEach((v, i) => {
    const x = (i / WINDOW) * w;
    const y = h * 0.62 - v * h * 0.45;
    i ? ctx.lineTo(x, y) : ctx.moveTo(x, y);
  });
  ctx.stroke();
}

function show(state) {
  $("hr").textContent = state.hr == null ? "–" : `${state.hr} bpm`;
  $("rhythm").textContent = state.regular == null ? "–" : state.regular ? "Regular" : "Irregular";
  $("temp").textContent = state.temp_c == null ? "–" : `${state.temp_c.toFixed(1)} °C`;
  $("hum").textContent = state.humidity == null ? "–" : `${Math.round(state.humidity)} %`;
  $("motion").textContent = state.motion ?? "–";
  $("ml").textContent = state.ml ? `${state.ml.label} (${Math.round(state.ml.confidence * 100)} %)` : "after 10 s";
  const list = $("alerts");
  list.innerHTML = "";
  if (!state.alerts.length) {
    list.innerHTML = '<li style="background:var(--ok-soft);color:var(--ok)">No alerts</li>';
  }
  for (const a of state.alerts) {
    const li = document.createElement("li");
    li.textContent = a.label;
    list.append(li);
  }
  // ask the AI again when the set of alerts changes
  const key = state.alerts.map((a) => a.type).sort().join();
  if (state.hr != null && key !== lastAlerts) {
    lastAlerts = key;
    safetyCheck();
  }
}

async function safetyCheck() {
  if (checking) return;
  checking = true;
  $("verdict-title").textContent = "AI is checking…";
  const { ok, data } = await post("/api/live/check");
  checking = false;
  const box = $("verdict");
  if (!ok) {
    box.className = "verdict";
    $("verdict-title").textContent = "AI unavailable";
    $("verdict-text").textContent = data.error;
    $("verdict-source").innerHTML = "";
    return;
  }
  box.className = `verdict ${data.level}`;
  $("verdict-title").textContent = data.title;
  $("verdict-text").textContent = data.message;
  $("verdict-source").innerHTML = sourceBadge(data.source, data.ms);
}

async function tick() {
  const body = { scenario: $("scenario").value, speed: Number($("speed").value) };
  if (position) Object.assign(body, position);
  const { ok, data } = await post("/api/live/tick", body);
  if (!ok) return stop(false);
  trace = trace.concat(data.ecg).slice(-WINDOW);
  draw();
  show(data.state);
}

async function start() {
  const { ok, data } = await post("/api/live/start", { scenario: $("scenario").value, speed: Number($("speed").value) });
  if (!ok) return alert(data.error);
  begin();
}

function begin() {
  running = true;
  lastAlerts = "";
  $("start").textContent = "Stop and save";
  $("saved").hidden = true;
  timer = setInterval(tick, 1000);
  tick();
}

async function stop(save = true) {
  running = false;
  clearInterval(timer);
  $("start").textContent = "Start";
  if (!save) return;
  const { data } = await post("/api/live/stop");
  const box = $("saved");
  box.hidden = false;
  box.innerHTML = data.saved
    ? `<h2>Run saved</h2><p>Rating ${data.delta >= 0 ? "+" : ""}${data.delta}: ${data.reasons.join(", ")}.</p>
       <a class="btn" href="/history/${data.run_id}">See the run</a>`
    : `<p>${data.message || data.error}</p>`;
}

$("start").addEventListener("click", () => (running ? stop() : start()));
$("share-location").addEventListener("change", (e) => {
  position = null;
  if (e.target.checked && navigator.geolocation) {
    navigator.geolocation.watchPosition(
      (p) => (position = { lat: p.coords.latitude, lon: p.coords.longitude }),
      () => (e.target.checked = false),
    );
  }
});
draw();
if (window.PG_RUNNING) begin();
