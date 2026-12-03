// IconForge UI — vanilla JS, no build step.
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const clone = (o) => JSON.parse(JSON.stringify(o));

const state = {
  defaultStyle: null,
  queue: [],          // {id, name, url, status, candidates, sourceId, style, slug, overwrite, origin}
  current: null,
  copiedStyle: null,
  library: null,
};
let uid = 0;

// ---------- api ----------
async function api(path, body, method) {
  const opt = { method: method || (body ? "POST" : "GET"), headers: {} };
  if (body instanceof FormData) opt.body = body;
  else if (body) { opt.body = JSON.stringify(body); opt.headers["Content-Type"] = "application/json"; }
  const r = await fetch(path, opt);
  if (!r.ok) {
    let msg = r.statusText;
    try { msg = (await r.json()).detail || msg; } catch {}
    throw new Error(msg);
  }
  return r.headers.get("content-type")?.includes("json") ? r.json() : r.blob();
}

function toast(msg, err = false) {
  const t = $("#toast");
  t.textContent = msg; t.className = "show" + (err ? " err" : "");
  clearTimeout(toast.t); toast.t = setTimeout(() => (t.className = ""), err ? 5000 : 2200);
}

// ---------- tabs ----------
$$("nav button").forEach((b) => b.onclick = () => showTab(b.dataset.tab));
function showTab(name) {
  $$("nav button").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  $$(".tab").forEach((t) => t.classList.toggle("active", t.id === "tab-" + name));
  if (name === "library") loadLibrary();
}

// ---------- status / settings ----------
function renderPills(a) {
  // [label, class, tooltip]
  const bgCpu = a.rembg && !a.rembg_gpu;
  const pills = [
    [bgCpu ? "AI background: CPU" : "AI background", a.rembg ? (bgCpu ? "warn" : "on") : "",
      bgCpu ? "onnxruntime can't use the GPU (CUDA/cuDNN libraries missing or wrong version), so AI background removal runs on the CPU and is slow. See README > GPU features." : ""],
    ["AI upscale", a.upscaler ? "on" : "", ""],
    [a.cuda ? `GPU: ${a.device}` : "CPU only", a.cuda ? "on" : "", ""],
    ...state.settingsPills.map(([n, on]) => [n, on ? "on" : "", ""]),
  ];
  $("#ai-status").innerHTML = "";
  for (const [n, cls, tip] of pills) {
    const el = document.createElement("span");
    el.className = `pill ${cls}`; el.textContent = n; if (tip) el.title = tip;
    $("#ai-status").appendChild(el);
  }
}

// The real device is only known once the model has loaded, so re-check after the first AI removal.
let rembgChecked = false;
async function recheckAiStatus() {
  if (rembgChecked) return; rembgChecked = true;
  try { renderPills((await api("/api/status")).ai); } catch {}
}

async function loadStatus() {
  const s = await api("/api/status");
  state.defaultStyle = s.default_style;
  state.settingsPills = [["Gemini", s.settings.gemini], ["Web search", s.settings.brave]];
  renderPills(s.ai);
  const f = $("#settings-form");
  f.github_repo.value = s.settings.github_repo || "";
  f.font_path.value = s.settings.font_path || "";
  f.auto_push.checked = s.settings.auto_push;
  f.gemini_api_key.placeholder = s.settings.gemini ? "saved (leave blank to keep)" : "not set";
  f.brave_api_key.placeholder = s.settings.brave ? "saved (leave blank to keep)" : "not set";
}
$("#settings-form").onsubmit = async (e) => {
  e.preventDefault();
  const f = e.target, body = { github_repo: f.github_repo.value.trim(), font_path: f.font_path.value.trim(), auto_push: f.auto_push.checked };
  if (f.gemini_api_key.value) body.gemini_api_key = f.gemini_api_key.value.trim();
  if (f.brave_api_key.value) body.brave_api_key = f.brave_api_key.value.trim();
  await api("/api/settings", body);
  f.gemini_api_key.value = f.brave_api_key.value = "";
  await loadStatus();
  toast("Settings saved");
};

// ---------- queue ----------
$("#add-queue").onclick = async () => {
  const text = $("#bulk").value.trim();
  if (!text) return;
  const { items } = await api("/api/parse", { text });
  const added = items.map((it) => newItem(it.name, it.url));
  $("#bulk").value = "";
  renderQueue();
  if (!state.current && added[0]) select(added[0]);
  runSearches();
};
$("#bulk").addEventListener("keydown", (e) => { if (e.key === "Enter" && e.ctrlKey) $("#add-queue").click(); });

function newItem(name, url = "", extra = {}) {
  const it = { id: ++uid, name, url, status: "pending", candidates: [], sourceId: null, style: clone(state.defaultStyle), tags: [], ...extra };
  state.queue.push(it);
  return it;
}

let searching = 0;
async function runSearches() {
  while (searching < 2) {
    const it = state.queue.find((q) => q.status === "pending");
    if (!it) return;
    searching++;
    it.status = "searching"; renderQueue();
    api("/api/search", { name: it.name, url: it.url, web: $("#opt-web").checked })
      .then((res) => {
        it.candidates = res.candidates; it.url = it.url || res.url || "";
        it.status = res.candidates.length ? "ready" : "no results";
        if (!it.sourceId && res.candidates[0]) pickCandidate(it, res.candidates[0], false);
      })
      .catch((e) => { it.status = "error"; it.error = e.message; })
      .finally(() => {
        searching--; renderQueue();
        if (state.current === it) { renderCands(); loadEditor(); }
        runSearches();
      });
  }
}

function retrySearch(it) {
  it.status = "pending"; it.error = null;
  renderQueue();
  if (state.current === it) renderCands();
  runSearches();
}

function renderQueue() {
  const ul = $("#queue");
  ul.innerHTML = "";
  for (const it of state.queue) {
    const li = document.createElement("li");
    li.className = (it === state.current ? "sel " : "") + (it.status === "saved" ? "saved" : it.status === "error" ? "error" : "");
    const failed = it.status === "error";
    li.innerHTML = `<span class="nm"></span><span class="st"></span>${failed ? '<button class="retry" title="Search again">↻ Retry</button>' : ""}<button class="x" title="Remove">×</button>`;
    $(".nm", li).textContent = it.name;
    $(".st", li).textContent = it.status === "ready" ? `${it.candidates.length}` : it.status;
    if (failed && it.error) $(".st", li).title = it.error;
    if (failed) $(".retry", li).onclick = (e) => { e.stopPropagation(); retrySearch(it); };
    li.onclick = () => select(it);
    $(".x", li).onclick = (e) => { e.stopPropagation(); removeItem(it); };
    ul.appendChild(li);
  }
}
function removeItem(it) {
  const i = state.queue.indexOf(it);
  state.queue.splice(i, 1);
  if (state.current === it) select(state.queue[i] || state.queue[i - 1] || null);
  renderQueue();
}

function select(it) {
  state.current = it;
  renderQueue(); renderCands(); loadEditor();
}

// ---------- candidates ----------
const TIERS = [["library", "Icon libraries"], ["site", "From the website"], ["web", "Web image search"], ["manual", "Manual / AI"]];
function renderCands() {
  const it = state.current, box = $("#cands");
  $("#cands-title").textContent = it ? it.name : "Candidates";
  $("#cands-info").textContent = it ? (it.url || "") : "";
  if (!it) { box.className = "muted empty"; box.textContent = "Add names or URLs on the left."; return; }
  if (it.status === "searching" || it.status === "pending") { box.className = "muted empty"; box.textContent = "Searching…"; return; }
  if (!it.candidates.length) { box.className = "muted empty"; box.textContent = it.error || "Nothing found. Use Manual below, or edit the name/URL and search again."; return; }
  box.className = ""; box.innerHTML = "";
  for (const [tier, title] of TIERS) {
    const list = it.candidates.filter((c) => c.tier === tier);
    if (!list.length) continue;
    const h = document.createElement("div"); h.className = "group-title"; h.textContent = `${title} · ${list.length}`;
    const g = document.createElement("div"); g.className = "grid";
    for (const c of list) {
      const d = document.createElement("div");
      d.className = "cand" + (it.sourceId === c.id ? " sel" : "");
      const low = !c.vector && Math.min(c.width, c.height) < 128;
      d.innerHTML = `<div class="thumb checker"><img loading="lazy" src="/api/source/${c.id}.png"></div>
        <div class="meta"><b></b><span class="${low ? "badge-low" : ""}">${c.vector ? "SVG" : `${c.width}×${c.height}`}</span></div>`;
      $("b", d).textContent = c.source.replace("site:", "");
      d.title = `${c.label}\n${c.url}`;
      d.onclick = () => pickCandidate(it, c);
      g.appendChild(d);
    }
    box.append(h, g);
  }
}

function pickCandidate(it, c, render = true) {
  it.sourceId = c.id; it.origin = c.source;
  // Simple Icons are monochrome black: tint with the brand colour.
  it.style.recolor = c.source === "simple-icons" && c.extra?.hex ? "#" + c.extra.hex : null;
  if (render && state.current === it) { renderCands(); loadEditor(); }
}

function addManual(it, c) {
  it.candidates = [c, ...it.candidates.filter((x) => x.id !== c.id)];
  if (it.status !== "saved") it.status = "ready";
  pickCandidate(it, c);
  renderQueue();
}

function ensureItem() {
  if (state.current) return state.current;
  const it = newItem("New icon"); it.status = "ready"; select(it); return it;
}

$("#upload").onchange = async (e) => { if (e.target.files[0]) await uploadFile(e.target.files[0]); e.target.value = ""; };
async function uploadFile(file) {
  const it = ensureItem();
  const fd = new FormData(); fd.append("file", file);
  try { addManual(it, await api("/api/upload", fd)); toast("Image added"); } catch (e) { toast(e.message, true); }
}
$("#use-url").onclick = async () => {
  const url = $("#img-url").value.trim(); if (!url) return;
  const it = ensureItem();
  try { addManual(it, await api("/api/fetch-url", { url })); $("#img-url").value = ""; } catch (e) { toast(e.message, true); }
};
$("#generate").onclick = async () => {
  const it = ensureItem(), btn = $("#generate");
  btn.disabled = true; btn.textContent = "Generating…";
  try { addManual(it, await api("/api/generate", { name: it.name, prompt: $("#gen-prompt").value.trim() })); }
  catch (e) { toast(e.message, true); }
  finally { btn.disabled = false; btn.textContent = "Generate with AI"; }
};
// Paste / drop anywhere
document.addEventListener("paste", (e) => {
  if (e.target.matches("input, textarea")) return;
  const f = [...e.clipboardData.files].find((f) => f.type.startsWith("image/"));
  if (f) { e.preventDefault(); uploadFile(f); }
});
document.addEventListener("dragover", (e) => { e.preventDefault(); document.body.classList.add("drop-hint"); });
document.addEventListener("dragleave", (e) => { if (!e.relatedTarget) document.body.classList.remove("drop-hint"); });
document.addEventListener("drop", (e) => {
  e.preventDefault(); document.body.classList.remove("drop-hint");
  const f = [...e.dataTransfer.files].find((f) => f.type.startsWith("image/") || /\.(ico|svg)$/i.test(f.name));
  if (f) uploadFile(f);
});

// ---------- editor ----------
const getK = (o, k) => k.split(".").reduce((a, p) => a?.[p], o);
const setK = (o, k, v) => { const ps = k.split("."); const last = ps.pop(); ps.reduce((a, p) => (a[p] ??= {}), o)[last] = v; };

const SWATCHES = ["#1c1c1e", "#000000", "#ffffff", "#f2f2f7", "#0a84ff", "#30d158", "#ff453a", "#ff9f0a", "#bf5af2", "#5e5ce6", "#64d2ff", "#2c2c2e"];
$("#swatches").innerHTML = SWATCHES.map((c) => `<button style="background:${c}" data-c="${c}" title="${c}"></button>`).join("");
$$("#swatches button").forEach((b) => b.onclick = () => {
  const it = state.current; if (!it) return;
  it.style.bg.color = b.dataset.c; if (it.style.bg.mode === "auto" || it.style.bg.mode === "transparent") it.style.bg.mode = "solid";
  loadEditor();
});

function loadEditor() {
  const it = state.current, ed = $("#editor");
  ed.classList.toggle("disabled", !it || !it.sourceId);
  if (!it) { $("#preview").removeAttribute("src"); return; }
  $("#f-name").value = it.name; $("#f-url").value = it.url || ""; $("#f-tags").value = (it.tags || []).join(", ");
  for (const el of $$("[data-k]", ed)) {
    const v = getK(it.style, el.dataset.k);
    if (el.type === "checkbox") el.checked = !!v; else el.value = v ?? "";
    showOutput(el);
  }
  $$("#bg-mode button").forEach((b) => b.classList.toggle("on", b.dataset.v === it.style.bg.mode));
  $$(".grad-only").forEach((el) => (el.style.display = it.style.bg.mode === "gradient" ? "" : "none"));
  $("#recolor-on").checked = !!it.style.recolor;
  if (it.style.recolor) $("#recolor-color").value = it.style.recolor;
  updatePreview();
}
function showOutput(el) {
  const out = el.parentElement.querySelector("output");
  if (out) out.textContent = el.value + (el.dataset.k.includes("angle") ? "°" : "");
}

for (const el of $$("#editor [data-k]")) {
  el.addEventListener("input", () => {
    const it = state.current; if (!it) return;
    let v = el.type === "checkbox" ? el.checked : el.value;
    if (el.type === "range") v = Number(v);
    setK(it.style, el.dataset.k, v);
    showOutput(el);
    if (el.dataset.k === "remove_bg.mode" && v !== "none" && it.style.bg.mode === "auto") {/* auto re-evaluates server side */}
    schedulePreview();
  });
}
$$("#bg-mode button").forEach((b) => b.onclick = () => { if (!state.current) return; state.current.style.bg.mode = b.dataset.v; loadEditor(); });
$("#recolor-on").onchange = () => { const it = state.current; it.style.recolor = $("#recolor-on").checked ? $("#recolor-color").value : null; schedulePreview(); };
$("#recolor-color").oninput = () => { const it = state.current; if ($("#recolor-on").checked) { it.style.recolor = $("#recolor-color").value; schedulePreview(); } };
$("#f-name").oninput = (e) => { state.current.name = e.target.value; renderQueue(); };
$("#f-url").oninput = (e) => (state.current.url = e.target.value);
$("#f-tags").oninput = (e) => (state.current.tags = e.target.value.split(",").map((s) => s.trim()).filter(Boolean));

let pvTimer, pvSeq = 0, pvUrl;
function schedulePreview() { clearTimeout(pvTimer); pvTimer = setTimeout(updatePreview, 120); }
async function updatePreview() {
  const it = state.current;
  if (!it?.sourceId) { $("#preview").removeAttribute("src"); ["#pv-256d", "#pv-256l", "#pv-64"].forEach((s) => $(s).removeAttribute("src")); return; }
  const seq = ++pvSeq;
  // Show "Working…" only if the render is slow (AI steps), so quick edits don't flicker.
  const busy = setTimeout(() => {
    if (seq !== pvSeq) return;
    $("#pv-busy-text").textContent = it.style.remove_bg?.mode === "ai" ? "Removing background…"
      : it.style.upscale === "ai" ? "Upscaling…" : "Working…";
    $("#pv-busy").hidden = false;
  }, 200);
  try {
    const blob = await api("/api/preview", { source_id: it.sourceId, style: it.style, size: 512 });
    if (seq !== pvSeq) return;
    if (pvUrl) URL.revokeObjectURL(pvUrl);
    pvUrl = URL.createObjectURL(blob);
    ["#preview", "#pv-256d", "#pv-256l", "#pv-64"].forEach((s) => ($(s).src = pvUrl));
    if (it.style.remove_bg?.mode === "ai") recheckAiStatus();
  } catch (e) { if (seq === pvSeq) toast(e.message, true); }
  finally { clearTimeout(busy); if (seq === pvSeq) $("#pv-busy").hidden = true; }
}

$("#reset-style").onclick = () => { const it = state.current; if (!it) return; const rc = it.style.recolor; it.style = clone(state.defaultStyle); it.style.recolor = rc; loadEditor(); };
$("#copy-style").onclick = () => { if (!state.current) return; state.copiedStyle = clone(state.current.style); toast("Style copied"); };
$("#paste-style").onclick = () => {
  const it = state.current; if (!it || !state.copiedStyle) return;
  const label = it.style.label.text, rc = it.style.recolor;
  it.style = clone(state.copiedStyle); it.style.label.text = label; it.style.recolor = rc;
  loadEditor(); toast("Style pasted");
};

async function save(next = false) {
  const it = state.current; if (!it?.sourceId) return;
  const btns = [$("#save"), $("#save-next")]; btns.forEach((b) => (b.disabled = true));
  try {
    const entry = await api("/api/save", {
      source_id: it.sourceId, name: it.name, url: it.url, tags: it.tags || [], style: it.style,
      slug: it.slug || null, overwrite: !!it.overwrite, origin: it.origin || "",
    });
    it.slug = entry.slug; it.overwrite = true; it.status = "saved";
    renderQueue();
    toast(`Saved icons/256/${entry.slug}.png` + (entry.git ? (entry.git.ok ? " · pushed" : " · push failed") : ""), entry.git && !entry.git.ok);
    if (next) {
      const i = state.queue.indexOf(it);
      const nxt = state.queue.slice(i + 1).find((q) => q.status !== "saved") || state.queue.find((q) => q.status !== "saved");
      if (nxt) select(nxt);
    }
  } catch (e) { toast(e.message, true); }
  finally { btns.forEach((b) => (b.disabled = false)); }
}
$("#save").onclick = () => save(false);
$("#save-next").onclick = () => save(true);
document.addEventListener("keydown", (e) => { if (e.key === "s" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); save(false); } });

// ---------- library ----------
async function loadLibrary() {
  state.library = await api("/api/library");
  renderLibrary();
}
function renderLibrary() {
  const lib = state.library; if (!lib) return;
  const q = $("#lib-search").value.toLowerCase().trim(), size = 256;
  const entries = Object.entries(lib.icons).filter(([slug, e]) =>
    !q || slug.includes(q) || e.name.toLowerCase().includes(q) || (e.tags || []).some((t) => t.toLowerCase().includes(q)) || (e.url || "").includes(q));
  $("#lib-count").textContent = `${entries.length} of ${Object.keys(lib.icons).length} icons`;
  const grid = $("#lib-grid"); grid.innerHTML = "";
  for (const [slug, e] of entries) {
    const d = document.createElement("div"); d.className = "lib-item";
    d.innerHTML = `<img loading="lazy" src="/icons/${size}/${slug}.png?v=${encodeURIComponent(e.updated)}" title="Edit"><div class="nm"></div>
      <div class="ops"><button data-a="link" title="Copy CDN link">Link</button><button data-a="dl">PNG</button><button data-a="del" title="Delete">✕</button></div>`;
    $(".nm", d).textContent = e.name; $(".nm", d).title = e.url || e.name;
    $("img", d).onclick = () => editFromLibrary(slug, e);
    $("[data-a=link]", d).onclick = () => {
      const link = lib.cdn_base ? `${lib.cdn_base}/${size}/${slug}.png` : `${location.origin}/icons/${size}/${slug}.png`;
      navigator.clipboard.writeText(link); toast(lib.cdn_base ? "CDN link copied" : "Local link copied (set GitHub repo in Settings for CDN links)");
    };
    $("[data-a=dl]", d).onclick = () => { const a = document.createElement("a"); a.href = `/icons/${size}/${slug}.png`; a.download = `${slug}.png`; a.click(); };
    $("[data-a=del]", d).onclick = async () => {
      if (!confirm(`Delete ${e.name}?`)) return;
      await api(`/api/library/${slug}`, null, "DELETE"); loadLibrary();
    };
    grid.appendChild(d);
  }
}
$("#lib-search").oninput = renderLibrary;
$("#sync").onclick = async () => {
  const b = $("#sync"); b.disabled = true;
  try { const r = await api("/api/git/sync", { message: "Update icons" }); toast(r.ok ? "Synced with GitHub" : "Push failed: " + r.log.slice(-200), !r.ok); }
  catch (e) { toast(e.message, true); } finally { b.disabled = false; }
};

function editFromLibrary(slug, e) {
  let it = state.queue.find((q) => q.slug === slug);
  if (!it) {
    const style = Object.assign(clone(state.defaultStyle), {});
    const merged = deepMerge(style, e.style || {});
    it = newItem(e.name, e.url, { slug, overwrite: true, status: "editing", sourceId: "lib-" + slug, style: merged, tags: e.tags || [], origin: e.origin });
    it.candidates = [{ id: "lib-" + slug, source: "library", tier: "manual", label: "saved source", url: "", width: 0, height: 0, vector: false, extra: {} }];
  }
  showTab("create"); select(it);
}
function deepMerge(a, b) {
  for (const [k, v] of Object.entries(b)) {
    if (v && typeof v === "object" && !Array.isArray(v) && a[k] && typeof a[k] === "object") deepMerge(a[k], v); else a[k] = v;
  }
  return a;
}

loadStatus().catch((e) => toast("Backend not reachable: " + e.message, true));
