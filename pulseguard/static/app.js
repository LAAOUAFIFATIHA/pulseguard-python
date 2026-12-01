// Small helpers shared by every page. All the logic runs in Python on the server.
const CSRF = document.querySelector('meta[name="csrf"]').content;

async function post(url, body = {}) {
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-CSRF-Token": CSRF },
    body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({ error: `Server error ${res.status}` }));
  return { ok: res.ok, status: res.status, data };
}

const sourceBadge = (source, ms) =>
  `<span class="pill ${source}">${source === "local" ? "On this computer" : "In the cloud"}</span>` +
  (ms != null ? ` <span class="small muted">${(ms / 1000).toFixed(1)} s</span>` : "");

// AI status in the sidebar
(async () => {
  const el = document.getElementById("ai-status");
  if (!el) return;
  try {
    const s = await (await fetch("/api/ai/status")).json();
    const local = s.local === "available" ? "local ✓" : "local ✗";
    const cloud = s.cloud === "available" ? "cloud ✓" : "cloud ✗";
    el.textContent = `AI: ${local} · ${cloud}`;
    el.title = `Local model: ${s.local_model} (${s.local}). Cloud model: ${s.cloud_model} (${s.cloud}).`;
  } catch {
    el.textContent = "AI: unknown";
  }
})();

// Urgent alerts from teammates, on every page
(function watchTeam() {
  const seen = new Set();
  const check = async () => {
    try {
      const res = await fetch("/api/team/status");
      if (!res.ok) return;
      const { urgent } = await res.json();
      const banner = document.getElementById("team-urgent");
      for (const m of urgent) {
        if (seen.has(m.id)) continue;
        seen.add(m.id);
        const where = m.lat != null ? ` Location: ${m.lat.toFixed(4)}, ${m.lon.toFixed(4)}.` : "";
        const text = `⚠️ ${m.name} has an urgent alert: ${(m.alerts || []).join(", ")}.${where} Check on them now.`;
        if (banner) { banner.textContent = text; banner.hidden = false; } else alert(text);
      }
      for (const id of [...seen]) if (!urgent.some((m) => m.id === id)) seen.delete(id);
      if (banner && !urgent.length) banner.hidden = true;
    } catch { /* offline: try again later */ }
  };
  if (document.getElementById("ai-status")) { check(); setInterval(check, 5000); }
})();
