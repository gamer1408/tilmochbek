/* Tilmochbek — sayt (Telegram orqali kirish) */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const JWT = "tilmochbek_jwt";
  let cfg = {}, me = null, jobId = null, es = null, pollTimer = null, loginTimer = null;

  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const money = (n) => Number(n).toLocaleString("ru-RU").replace(/ /g, " ");
  const auth = () => { try { const t = localStorage.getItem(JWT); return t ? { Authorization: "Bearer " + t } : {}; } catch (e) { return {}; } };
  function toast(msg, ms) {
    const t = $("toast"); t.textContent = msg; t.classList.remove("hidden");
    clearTimeout(toast._t); toast._t = setTimeout(() => t.classList.add("hidden"), ms || 3500);
  }
  async function api(url, opt) {
    const o = Object.assign({}, opt); o.headers = Object.assign({ "Content-Type": "application/json" }, auth(), o.headers || {});
    const r = await fetch(url, o); let d = {}; try { d = await r.json(); } catch (e) {}
    return { ok: r.ok, status: r.status, data: d };
  }

  /* ---------- sessiya ---------- */
  async function loadMe() {
    try {
      const { data } = await api("/api/user/me");
      if (data.authenticated && data.user) { me = data.user; showUser(data); loadHistory(); }
      else { me = null; showGuest(); }
    } catch (e) { showGuest(); }
  }
  function showGuest() {
    $("loginBtn").classList.remove("hidden"); $("userBox").classList.add("hidden");
    $("videolarim").classList.add("hidden");
    $("quotaNote").textContent = "Birinchi video bepul: natijani ko'ring, keyin qaror qiling.";
  }
  function showUser(d) {
    const u = d.user, q = d.usage || {};
    $("loginBtn").classList.add("hidden"); $("userBox").classList.remove("hidden");
    $("userName").textContent = (u.full_name || "Men").split(" ")[0];
    $("userLeft").textContent = q.videos_remaining != null ? q.videos_remaining : "";
    if (q.plan_name) {
      const when = q.expires_at ? ` · ${q.expires_at.slice(0, 10)} gacha` : (q.resets_at ? ` · yangilanishi ${q.resets_at.slice(0, 10)}` : "");
      $("quotaNote").textContent = `Tarif: ${q.plan_name}${when}. Qolgan videolar: ${q.videos_remaining}.`;
    }
    window._ref = d.referral_url || "";
  }
  function logout() { try { localStorage.removeItem(JWT); } catch (e) {} me = null; showGuest(); closeMenu(); toast("Chiqdingiz"); }

  /* ---------- Telegram orqali kirish ---------- */
  async function startLogin() {
    $("loginModal").classList.remove("hidden");
    $("lmWait").classList.add("hidden");
    const go = $("lmGo"); go.textContent = "Tayyorlanmoqda..."; go.removeAttribute("href");
    const { ok, data } = await api("/api/auth/tg/start", { method: "POST", body: "{}" });
    if (!ok || !data.token) { go.textContent = "Qayta urinib ko'ring"; toast("Hozir ulanib bo'lmadi"); return; }
    go.href = data.url; go.textContent = "Telegramni ochish";
    $("lmLink").href = data.url; $("lmLink").textContent = data.url.replace("https://", "");
    let tries = 0; clearInterval(loginTimer);
    const begin = () => { $("lmWait").classList.remove("hidden"); };
    go.onclick = begin;
    loginTimer = setInterval(async () => {
      tries++; if (tries > 110) { stopLogin(); toast("Vaqt tugadi. Qayta urinib ko'ring."); return; }
      const r = await api("/api/auth/tg/poll?token=" + encodeURIComponent(data.token));
      if (r.data.status === "ok") {
        try { localStorage.setItem(JWT, r.data.access_token); } catch (e) {}
        stopLogin(); toast("Xush kelibsiz, " + (r.data.user.full_name || "")); loadMe();
      } else if (r.data.status === "expired") { stopLogin(); toast("Havola eskirdi. Qayta urinib ko'ring."); }
    }, 2500);
  }
  function stopLogin() { clearInterval(loginTimer); $("loginModal").classList.add("hidden"); }

  /* ---------- menyu ---------- */
  function closeMenu() { $("userMenu").classList.add("hidden"); }

  /* ---------- tariflar ---------- */
  const PITCH = {
    free: "Birinchi darsingiz bizdan: natijani ko'ring, keyin qaror qiling.",
    weekly: "Bir hafta, 10 ta dars. Bitta tushlik narxiga yangi soha bilan tanishing.",
    monthly: "Har kuni bitta yangi bilim: bir oyda 35 ta dunyo darajasidagi dars.",
    vip: "Kuniga 2 ta dars, 2 soatlik ma'ruzalar ham: kanal, o'quvchilar va jiddiy o'rganish uchun.",
  };
  function renderPlans() {
    const g = $("plans"); if (!cfg.plans) return;
    g.innerHTML = cfg.plans.map((p) => `
      <div class="plan ${p.key === "monthly" ? "hot" : ""}">
        ${p.key === "monthly" ? '<span class="tag">OMMABOP</span>' : ""}
        <h3>${esc(p.name)}</h3>
        <div class="old">${p.old_price ? money(p.old_price) + " so'm" : ""}</div>
        <div class="price">${p.price ? money(p.price) : "Bepul"} <small>${p.price ? "so'm" : ""}</small></div>
        ${PITCH[p.key] ? `<p class="pitch">${PITCH[p.key]}</p>` : ""}
        <ul><li>${p.videos} ta video / ${p.days} kun</li><li>Har biri ${p.max_minutes} daqiqagacha</li><li>Erkak va ayol ovozi</li><li>Sayt va Telegram bot</li></ul>
        ${p.price ? `<button class="btn btn-line" data-plan="${esc(p.key)}" type="button">Sotib olish</button>` : `<span class="note">Kirgan zahoti yoqiladi</span>`}
      </div>`).join("");
  }
  async function buy(key) {
    if (!me) { startLogin(); return; }
    if (cfg.click_enabled) {
      const r = await api("/api/payments/click", { method: "POST", body: JSON.stringify({ plan: key }) });
      if (r.ok && r.data.url) { location.href = r.data.url; return; }
      toast(r.data.detail || "To'lovni boshlab bo'lmadi"); return;
    }
    // qo'lda to'lov: bot ichida tarifni tanlab, chekni yuboradi
    const bot = cfg.telegram_bot || "tilmoch_bek_bot";
    toast("To'lov Telegram botda: tarifni tanlang va chekni yuboring.", 5000);
    window.open("https://t.me/" + bot + "?start=buy_" + key, "_blank", "noopener");
  }

  /* ---------- dublyaj ---------- */
  const STEPS = [[10, 30], [30, 50], [50, 70], [70, 90], [90, 100]];
  function paint(d) {
    const pct = Math.max(0, Math.min(100, d.progress || 0));
    $("pBar").style.width = pct + "%"; $("pPct").textContent = pct + "%";
    $("pText").textContent = d.message || "Bajarilmoqda...";
    document.querySelectorAll(".steps li").forEach((li, i) => {
      li.className = pct >= STEPS[i][1] ? "done" : pct >= STEPS[i][0] ? "on" : "";
    });
  }
  function resetUI() {
    $("progress").classList.add("hidden"); $("submitBtn").disabled = false;
    if (es) { es.close(); es = null; } clearInterval(pollTimer);
  }
  async function submit(e) {
    e.preventDefault();
    const url = $("youtubeUrl").value.trim(); if (!url) return;
    if (!me) { startLogin(); return; }
    const voice = document.querySelector('input[name="voice"]:checked').value;
    $("submitBtn").disabled = true; $("result").classList.add("hidden");
    $("progress").classList.remove("hidden"); paint({ progress: 3, message: "Boshlanmoqda..." });
    $("progress").scrollIntoView({ behavior: "smooth", block: "center" });
    const r = await api("/api/dub", { method: "POST", body: JSON.stringify({ url, voice_gender: voice }) });
    if (!r.ok) {
      resetUI();
      if (r.status === 401) { startLogin(); return; }
      toast(typeof r.data.detail === "string" ? r.data.detail : "So'rovda xatolik", 6000);
      if (r.status === 402) location.hash = "#tariflar";
      return;
    }
    jobId = r.data.job_id;
    r.data.status === "completed" ? details(jobId) : listen(jobId);
  }
  function finish(d) {
    if (d.status === "completed") { resetUI(); showResult(d); loadMe(); }
    else if (d.status === "failed") { resetUI(); toast("Xatolik: " + (d.error || d.message || "noma'lum"), 8000); }
  }
  function listen(id) {
    if (es) es.close();
    es = new EventSource(`/api/progress/${id}?sse=true`);
    es.onmessage = (ev) => { try { const d = JSON.parse(ev.data); paint(d); finish(d); } catch (e) {} };
    es.onerror = () => { es.close(); es = null; poll(id); };
  }
  function poll(id) {
    clearInterval(pollTimer);
    pollTimer = setInterval(async () => {
      const r = await api(`/api/progress/${id}`); if (!r.ok) return;
      paint(r.data); if (r.data.status === "completed" || r.data.status === "failed") { clearInterval(pollTimer); finish(r.data); }
    }, 2000);
  }
  async function details(id) {
    const r = await api(`/api/progress/${id}`);
    if (r.data.status === "expired") { resetUI(); toast(r.data.message || "Fayl muddati tugagan.", 6000); return; }
    finish(r.data);
  }
  function showResult(d, titleOverride, idOverride) {
    $("rTitle").textContent = titleOverride || d.title || "Tayyor video";
    const v = $("rVideo"); v.src = d.video_url; v.load();
    const rid = idOverride || d.job_id || d.id || jobId || "";
    $("rDownload").href = rid ? "/d/" + rid + "/file" : d.video_url;
    $("rCopy").dataset.id = idOverride || d.job_id || d.id || jobId || "";
    const segs = d.segments || [];
    $("rSegs").innerHTML = segs.length
      ? segs.map((s) => `<p>${esc(s.translated_text || s.text)}${s.text && s.text !== s.translated_text ? `<small>${esc(s.text)}</small>` : ""}</p>`).join("")
      : '<p style="border:0">Matn mavjud emas.</p>';
    $("result").classList.remove("hidden");
    $("result").scrollIntoView({ behavior: "smooth", block: "center" });
    loadHistory();
  }

  /* ---------- videolarim ---------- */
  async function loadHistory() {
    if (!me) return;
    const r = await api("/api/user/history"); if (!r.ok) return;
    const h = r.data.history || [], box = $("history"), recs = r.data.recommendations || [];
    $("videolarim").classList.toggle("hidden", h.length === 0 && recs.length === 0);
    $("recsBox").classList.toggle("hidden", recs.length === 0);
    $("recs").innerHTML = recs.map((it) => {
      const date = it.opened_at ? new Date(it.opened_at).toLocaleDateString("uz-UZ") : "";
      return `<div class="item"><div><h4>${esc(it.title || "Video")}</h4><small>${date} · ${Math.round((it.duration || 0) / 60)} daqiqa</small></div>
        <div class="grp"><a class="btn btn-line" href="${esc(it.url)}" target="_blank" rel="noopener">Ko'rish</a><a class="btn btn-ink" href="${esc(it.download)}">Yuklab olish</a></div></div>`;
    }).join("");
    box.innerHTML = h.map((it, i) => {
      const live = !it.expired && it.video_url;
      const date = it.created_at ? new Date(it.created_at).toLocaleDateString("uz-UZ") : "";
      return `<div class="item ${live ? "" : "off"}"><div><h4>${esc(it.video_title || "Video")}</h4>
        <small>${date} · ${it.voice_gender === "female" ? "Madina" : "Sardor"}${live ? (it.permanent ? " · doimiy saqlanadi" : "") : " · muddati tugagan (24 soat)"}</small></div>
        ${live ? `<div class="grp"><button class="btn btn-line" data-play="${i}" type="button">Ko'rish</button><button class="btn btn-line" data-copy="${esc(it.id)}" type="button">Havola</button><a class="btn btn-ink" href="/d/${esc(it.id)}/file">Yuklab olish</a></div>` : ""}</div>`;
    }).join("");
    box._items = h;
  }

  function copyLink(id) {
    if (!id) return;
    const url = location.origin + "/d/" + id;
    (navigator.clipboard ? navigator.clipboard.writeText(url) : Promise.reject()).then(() => toast("Havola nusxalandi. Ochsangiz, video ko'rinadi."), () => toast(url, 9000));
  }

  /* ---------- ulash ---------- */
  document.addEventListener("click", (e) => {
    const t = e.target;
    const plan = t.closest("[data-plan]"); if (plan) { buy(plan.dataset.plan); return; }
    const play = t.closest("[data-play]");
    if (play) { const it = $("history")._items[+play.dataset.play]; showResult({ video_url: it.video_url, title: it.video_title, segments: [] }, it.video_title, it.id); return; }
    const cp = t.closest("[data-copy]"); if (cp) { copyLink(cp.dataset.copy); return; }
    if (t.closest("[data-close]")) closeMenu();
    if (!t.closest(".auth")) closeMenu();
  });
  $("rCopy").addEventListener("click", () => copyLink($("rCopy").dataset.id));
  $("loginBtn").addEventListener("click", startLogin);
  $("lmClose").addEventListener("click", stopLogin);
  $("loginModal").addEventListener("click", (e) => { if (e.target === $("loginModal")) stopLogin(); });
  $("userBtn").addEventListener("click", () => $("userMenu").classList.toggle("hidden"));
  $("logoutBtn").addEventListener("click", logout);
  $("refBtn").addEventListener("click", () => {
    closeMenu(); if (!window._ref) return;
    (navigator.clipboard ? navigator.clipboard.writeText(window._ref) : Promise.reject()).then(() => toast("Havola nusxalandi: do'stingizga yuboring"), () => toast(window._ref, 8000));
  });
  $("dubForm").addEventListener("submit", submit);
  $("rAgain").addEventListener("click", () => { $("result").classList.add("hidden"); $("youtubeUrl").value = ""; $("youtubeUrl").focus(); window.scrollTo({ top: 0, behavior: "smooth" }); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") { stopLogin(); closeMenu(); } });

  (async function init() {
    try { const r = await fetch("/api/config"); cfg = await r.json(); } catch (e) {}
    if (cfg.telegram_bot) $("botLink").href = "https://t.me/" + cfg.telegram_bot;
    if (cfg.telegram_bot) $("partnerBtn").href = "https://t.me/" + cfg.telegram_bot + "?start=hamkor";
    try { const w = await (await fetch("/api/partner/stats")).json(); if (w.waitlist) $("wlCount").textContent = "Hozir waitlistda: " + w.waitlist + " kishi"; } catch (e) {}
    renderPlans(); loadMe();
  })();
})();
