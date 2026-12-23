/* Tilmochbek — sayt (Telegram orqali kirish, dublyaj, Videolarim, TOP-10, tariflar, hisob, taklif) */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const JWT = "tilmochbek_jwt";
  const RM = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
  let cfg = {}, me = null, meData = null, jobId = null, es = null, pollTimer = null, loginTimer = null, lastFocus = null;

  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const money = (n) => Number(n || 0).toLocaleString("ru-RU").replace(/\s/g, " ");
  const bot = () => cfg.telegram_bot || "tilmoch_bek_bot";
  const ytId = (u) => { const m = String(u || "").match(/(?:v=|youtu\.be\/|shorts\/|live\/|embed\/)([\w-]{6,20})/); return m ? m[1] : ""; };
  const thumbOf = (url, given) => given || (ytId(url) ? `https://i.ytimg.com/vi/${ytId(url)}/hqdefault.jpg` : "");
  const OY = ["yanvar", "fevral", "mart", "aprel", "may", "iyun", "iyul", "avgust", "sentabr", "oktabr", "noyabr", "dekabr"];
  const fmtDate = (iso) => { if (!iso) return ""; const d = new Date(iso); return isNaN(d) ? "" : `${d.getDate()}-${OY[d.getMonth()]}, ${d.getFullYear()}`; };
  const mins = (sec) => Math.max(1, Math.round((sec || 0) / 60));
  const clock = (sec) => { sec = Math.max(0, Math.floor(sec || 0)); const m = Math.floor(sec / 60), s = sec % 60; return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`; };
  const auth = () => { try { const t = localStorage.getItem(JWT); return t ? { Authorization: "Bearer " + t } : {}; } catch (e) { return {}; } };

  function toast(msg, ms) {
    const t = $("toast"); t.textContent = msg; t.classList.remove("hidden");
    clearTimeout(toast._t); toast._t = setTimeout(() => t.classList.add("hidden"), ms || 3500);
  }
  async function api(url, opt) {
    const o = Object.assign({}, opt); o.headers = Object.assign({ "Content-Type": "application/json" }, auth(), o.headers || {});
    try {
      const r = await fetch(url, o); let d = {}; try { d = await r.json(); } catch (e) {}
      return { ok: r.ok, status: r.status, data: d };
    } catch (e) { return { ok: false, status: 0, data: {} }; }
  }
  function copy(text, okMsg) {
    (navigator.clipboard ? navigator.clipboard.writeText(text) : Promise.reject()).then(() => toast(okMsg), () => toast(text, 9000));
  }
  function focusUrl() {
    window.scrollTo({ top: 0, behavior: RM() ? "auto" : "smooth" });
    setTimeout(() => $("youtubeUrl").focus({ preventScroll: true }), RM() ? 0 : 350);
  }

  /* ---------- sessiya ---------- */
  async function loadMe() {
    const { data } = await api("/api/user/me");
    if (data.authenticated && data.user) { me = data.user; meData = data; showUser(data); loadHistory(); loadPayments(); }
    else { me = null; meData = null; showGuest(); }
    renderPlans();
  }
  function toggleUserUI(on) {
    $("loginBtn").classList.toggle("hidden", on); $("userBox").classList.toggle("hidden", !on);
    $("navGuest").classList.toggle("hidden", on); $("navUser").classList.toggle("hidden", !on);
    ["videolarim", "hisobim", "taklif"].forEach((id) => $(id).classList.toggle("hidden", !on));
  }
  function showGuest() {
    toggleUserUI(false);
    $("quotaNote").textContent = "Birinchi video bepul: natijani ko'ring, keyin qaror qiling.";
  }
  function showUser(d) {
    const u = d.user, q = d.usage || {};
    toggleUserUI(true);
    const first = (u.full_name || "Men").trim().split(/\s+/)[0];
    $("userName").textContent = first; $("userInitial").textContent = first.charAt(0).toUpperCase();
    $("userLeft").textContent = q.videos_remaining != null ? `${q.videos_remaining} ta video qoldi` : "";
    $("menuHead").textContent = (u.telegram_username ? "@" + u.telegram_username + " · " : "") + (q.plan_name || "");
    if (q.plan_name) {
      const when = q.expires_at ? ` · ${q.expires_at.slice(0, 10)} gacha` : "";
      $("quotaNote").textContent = `Tarif: ${q.plan_name}${when}. Qolgan videolar: ${q.videos_remaining}.`;
    }
    $("accPlan").textContent = q.plan_name || "Bepul";
    $("accState").textContent = q.plan && q.plan !== "free" ? "Faol" : "";
    $("accExp").textContent = q.expires_at ? q.expires_at.slice(0, 10) : "—";
    $("accUsed").textContent = q.videos_total != null ? `${q.videos_used} / ${q.videos_total}` : "—";
    $("accLeft").textContent = q.videos_remaining != null ? `${q.videos_remaining} ta${q.bonus_videos ? ` (bonus: ${q.bonus_videos})` : ""}` : "—";
    $("accMax").textContent = q.max_minutes ? `${q.max_minutes} daqiqa` : "—";
    $("refLink").value = d.referral_url || "";
  }
  function logout() { try { localStorage.removeItem(JWT); } catch (e) {} closeMenu(); toast("Chiqdingiz"); loadMe(); }

  /* ---------- Telegram orqali kirish ---------- */
  function lmState(step, title, text, btnText) {
    $("lmStep").textContent = step; $("lmTitle").textContent = title; $("lmText").textContent = text;
    if (btnText) $("lmGo").textContent = btnText;
  }
  async function startLogin() {
    lastFocus = document.activeElement;
    $("loginModal").classList.remove("hidden");
    setTimeout(() => $("loginModal").querySelector(".modal-box").focus(), 0);
    $("lmWait").classList.add("hidden");
    lmState("01 · Boshlang'ich", "Telegram orqali kirish", "Parol va ro'yxatdan o'tish shart emas. Botni oching va «Tasdiqlayman» tugmasini bosing.", "Tayyorlanmoqda…");
    const go = $("lmGo"); go.removeAttribute("href"); go.onclick = null;
    const { ok, data } = await api("/api/auth/tg/start", { method: "POST", body: "{}" });
    if (!ok || !data.token) {
      lmState("Xatolik", "Hozir ulanib bo'lmadi", "Internet aloqasini tekshirib, qayta urinib ko'ring.", "Qayta urinish");
      go.href = "#"; go.onclick = (e) => { e.preventDefault(); startLogin(); }; return;
    }
    lmState("01 · Boshlang'ich", "Telegram orqali kirish", "Parol va ro'yxatdan o'tish shart emas. Botni oching va «Tasdiqlayman» tugmasini bosing.", "Telegramni ochish");
    go.href = data.url;
    $("lmLink").href = data.url; $("lmLink").textContent = data.url.replace("https://", "");
    go.onclick = () => {
      $("lmWait").classList.remove("hidden");
      lmState("02 · Kutilmoqda", "Tasdiqlashni kutyapman…", `@${bot()} da «Tasdiqlayman» tugmasini bosing. Sahifa o'zi yangilanadi.`, "Telegramni qayta ochish");
    };
    let tries = 0; clearInterval(loginTimer);
    loginTimer = setInterval(async () => {
      tries++;
      const r = await api("/api/auth/tg/poll?token=" + encodeURIComponent(data.token));
      if (r.data.status === "ok") {
        try { localStorage.setItem(JWT, r.data.access_token); } catch (e) {}
        stopLogin(); toast("Xush kelibsiz, " + ((r.data.user || {}).full_name || "")); loadMe();
      } else if (r.data.status === "expired" || tries > 110) {
        clearInterval(loginTimer); $("lmWait").classList.add("hidden");
        lmState("03 · Muddati tugadi", "Havola eskirdi, qayta urining", "Xavfsizlik uchun kirish havolasi bir necha daqiqadan keyin yaroqsiz bo'ladi.", "Qayta urinish");
        go.href = "#"; go.onclick = (e) => { e.preventDefault(); startLogin(); };
      }
    }, 2500);
  }
  function stopLogin() {
    clearInterval(loginTimer);
    const was = !$("loginModal").classList.contains("hidden");
    $("loginModal").classList.add("hidden");
    if (was && lastFocus && lastFocus.focus) lastFocus.focus();
  }

  /* ---------- menyu ---------- */
  function closeMenu() { $("userMenu").classList.add("hidden"); $("userBtn").setAttribute("aria-expanded", "false"); }

  /* ---------- tariflar ---------- */
  const PITCH = {
    free: "Birinchi darsingiz bizdan: natijani ko'ring, keyin qaror qiling.",
    weekly: "Bitta tushlik narxiga bir hafta davomida 10 ta dars.",
    monthly: "Har kuni bitta yangi bilim: bir oyda 35 ta dars.",
    vip: "Kuniga 2 ta dars, 2 soatlik ma'ruzalar ham.",
  };
  const SHORT = { free: "Bepul", weekly: "Haftalik", monthly: "Oylik", vip: "VIP" };
  function renderPlans() {
    const g = $("plans"); if (!cfg.plans) return;
    const prices = (meData && meData.prices) || {}, disc = (meData && meData.discount_pct) || 0;
    $("plansNote").textContent = "Bot va saytda bitta umumiy limit. " + (cfg.click_enabled ? "Click orqali to'lasangiz, tarif darhol yoqiladi." : "To'lov Telegram bot orqali: tarif chek tasdiqlangach yoqiladi.");
    g.innerHTML = cfg.plans.map((p) => {
      const hot = p.key === "monthly", price = prices[p.key] != null ? prices[p.key] : p.price;
      const old = price !== p.price ? p.price : p.old_price;
      return `<div class="plan ${hot ? "hot" : ""}"><div>
        <div class="plan-top"><h3 class="h3">${esc(SHORT[p.key] || p.name)}</h3>${hot ? '<span class="chip-accent">Ommabop</span>' : ""}</div>
        <div class="old tnum">${old ? money(old) + " so'm" : ""}${price !== p.price && disc ? `<span class="disc">−${disc}%</span>` : ""}</div>
        <div class="price">${money(price)} so'm</div>
        <p class="meta">${p.videos} ta video · har biri ${p.max_minutes} daqiqagacha</p>
        <p class="pitch">${esc(PITCH[p.key] || "")}</p></div>
        ${p.price ? `<button class="btn ${hot ? "btn-primary" : ""} btn-block" data-plan="${esc(p.key)}" type="button">Sotib olish</button>`
                  : `<a class="btn btn-block" href="#asosiy" data-focus-url>Boshlash</a>`}
      </div>`;
    }).join("");
  }
  async function buy(key) {
    if (!me) { startLogin(); return; }
    if (cfg.click_enabled) {
      const r = await api("/api/payments/click", { method: "POST", body: JSON.stringify({ plan: key }) });
      if (r.ok && r.data.url) { location.href = r.data.url; return; }
      toast(r.data.detail || "To'lovni boshlab bo'lmadi");
      return;
    }
    toast("To'lov Telegram botda: tarifni tanlang va chekni yuboring.", 5000);
    window.open(`https://t.me/${bot()}?start=buy_${key}`, "_blank", "noopener");
  }

  /* ---------- xatolar ---------- */
  function showError(kind, text) {
    const box = $("errBox"), acts = [];
    let kicker = "Xatolik", title = "Video tayyorlanmadi";
    if (kind === "limit") {
      kicker = "Limit tugagan"; title = "Tarif limitingiz tugadi";
      acts.push(`<a class="btn btn-primary" href="#tariflar">Tariflarga o'tish</a>`, `<a class="btn" href="#taklif">Do'st taklif qilib +1 video olish</a>`);
    } else if (kind === "long") {
      kicker = "Davomiylik chegarasi"; title = "Video tarif uzunligidan uzun";
      acts.push(`<a class="btn btn-primary" href="#tariflar">Tarifni oshirish</a>`);
    } else if (kind === "youtube") {
      kicker = "YouTube cheklovi"; title = "YouTube videoni bermadi";
      acts.push(`<a class="btn btn-primary" href="https://t.me/${bot()}" target="_blank" rel="noopener">Botga fayl yuborish</a>`, `<button class="btn" type="button" data-focus-url>Boshqa havola</button>`);
    } else {
      acts.push(`<button class="btn btn-primary" type="button" data-focus-url>Qayta urinish</button>`);
    }
    $("errKicker").textContent = kicker; $("errTitle").textContent = title; $("errText").textContent = text || "";
    $("errActions").innerHTML = acts.join("");
    box.classList.remove("hidden");
    box.scrollIntoView({ behavior: RM() ? "auto" : "smooth", block: "center" });
  }
  function classify(status, text) {
    const t = String(text || "").toLowerCase();
    if (status === 402 && t.includes("uzun")) return "long";
    if (status === 402) return "limit";
    if (t.includes("youtube") && (t.includes("ruxsat") || t.includes("bermadi"))) return "youtube";
    if (t.includes("juda uzun")) return "long";
    return "other";
  }

  /* ---------- dublyaj ---------- */
  const STEPS = [[10, 30], [30, 50], [50, 70], [70, 90], [90, 100]];
  function paint(d) {
    const pct = Math.max(0, Math.min(100, d.progress || 0));
    $("pBar").style.width = pct + "%"; $("pPct").textContent = pct + "%";
    $("pText").textContent = d.message || "Bajarilmoqda…";
    if (d.title && d.title !== "Yuklanmoqda...") $("pTitle").textContent = d.title;
    document.querySelectorAll(".steps li").forEach((li, i) => {
      const done = pct >= STEPS[i][1], on = !done && pct >= STEPS[i][0];
      li.className = done ? "done" : on ? "on" : "";
      li.querySelector("small").textContent = done ? "Tayyor" : on ? "Jarayonda" : "Kutilmoqda";
    });
  }
  function resetUI() {
    $("progress").classList.add("hidden"); $("submitBtn").disabled = false;
    if (es) { es.close(); es = null; } clearInterval(pollTimer);
  }
  async function submit(e) {
    e.preventDefault();
    const url = $("youtubeUrl").value.trim();
    if (!url || !ytId(url)) { toast("To'liq YouTube havolasini qo'ying (youtube.com yoki youtu.be)."); $("youtubeUrl").focus(); return; }
    if (!me) { startLogin(); return; }
    $("errBox").classList.add("hidden"); $("result").classList.add("hidden");
    $("submitBtn").disabled = true; $("pTitle").textContent = "Video tayyorlanmoqda";
    $("progress").classList.remove("hidden"); paint({ progress: 3, message: "Boshlanmoqda…" });
    $("progress").scrollIntoView({ behavior: RM() ? "auto" : "smooth", block: "center" });
    const r = await api("/api/dub", { method: "POST", body: JSON.stringify({ url, voice_gender: $("voice").value }) });
    if (!r.ok) {
      resetUI();
      if (r.status === 401) { startLogin(); return; }
      const msg = typeof r.data.detail === "string" ? r.data.detail : "So'rovda xatolik. Qayta urinib ko'ring.";
      showError(classify(r.status, msg), msg); return;
    }
    jobId = r.data.job_id;
    r.data.status === "completed" ? details(jobId) : listen(jobId);
  }
  function finish(d) {
    if (d.status === "completed") { resetUI(); showResult(d); loadMe(); }
    else if (d.status === "failed") { resetUI(); const m = d.error || d.message || "Noma'lum xatolik"; showError(classify(0, m), m); }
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
    if (r.data.status === "expired") { resetUI(); showError("other", r.data.message || "Fayl muddati tugagan."); return; }
    finish(r.data);
  }
  function segHtml(segs) {
    return segs.length ? segs.map((s) => `<div class="seg"><time>${clock(s.start)}</time><p>${esc(s.translated_text || s.text)}</p>${s.text && s.translated_text && s.text !== s.translated_text ? `<small>${esc(s.text)}</small>` : ""}</div>`).join("")
      : '<p class="sm faint" style="padding:12px 0">Matn mavjud emas.</p>';
  }
  function showResult(d) {
    const id = d.job_id || d.id || jobId || "";
    $("rTitle").textContent = d.title || "Tayyor video";
    const v = $("rVideo"); v.src = d.video_url; v.load();
    $("rDownload").href = id ? `/d/${id}/file` : d.video_url;
    $("rCopy").dataset.id = id;
    const segs = d.segments || [];
    $("rSegs").innerHTML = segHtml(segs);
    $("rSegs")._text = segs.map((s) => s.translated_text || s.text).join("\n");
    $("result").classList.remove("hidden");
    $("result").scrollIntoView({ behavior: RM() ? "auto" : "smooth", block: "start" });
  }

  /* ---------- Videolarim, tavsiyalar, TOP-10 ---------- */
  function vcard(o) {
    const th = o.thumb ? ` style="background-image:url('${esc(o.thumb)}')"` : "";
    return `<article class="vcard"><div class="thumb"${th}></div><div class="vbody">
      <div class="vmeta"><span>${esc(o.meta)}</span>${o.tag ? `<span class="tag">${esc(o.tag)}</span>` : ""}</div>
      <h4>${esc(o.title)}</h4><div class="actions">${o.actions}</div></div></article>`;
  }
  async function loadHistory() {
    if (!me) return;
    const r = await api("/api/user/history"); if (!r.ok) return;
    const h = r.data.history || [], recs = r.data.recommendations || [];
    $("history").innerHTML = h.map((it) => vcard({
      thumb: thumbOf(it.youtube_url, it.thumbnail), meta: fmtDate(it.created_at),
      tag: it.voice_gender === "female" ? "Ayol ovozi" : "Erkak ovozi", title: it.video_title || "Video",
      actions: it.expired ? '<span class="xs faint">Muddati tugagan</span>'
        : `<a class="btn btn-primary" href="/d/${esc(it.id)}" target="_blank" rel="noopener">Ko'rish</a><button class="btn" type="button" data-copy="${esc(it.id)}">Havola</button><a class="btn btn-ghost" href="/d/${esc(it.id)}/file">Yuklab olish</a>`,
    })).join("");
    $("histEmpty").classList.toggle("hidden", h.length > 0);
    $("recsBox").classList.toggle("hidden", recs.length === 0);
    $("recs").innerHTML = recs.map((it) => `<div class="row"><div><p class="xs" style="color:var(--color-accent)">Kanal tavsiyasi · limitdan ayirilmagan</p><h4>${esc(it.title || "Video")}</h4><p class="xs faint">${mins(it.duration)} daqiqa · o'zbekcha ovoz va subtitr</p></div><a class="btn btn-sm" href="${esc(it.url)}" target="_blank" rel="noopener">Ko'rish</a></div>`).join("");
  }
  async function loadTop() {
    const r = await api("/api/top10"); const items = (r.data && r.data.items) || [];
    $("top10").classList.toggle("hidden", items.length === 0);
    $("top").innerHTML = items.map((it, i) => vcard({
      thumb: it.video_key ? `https://i.ytimg.com/vi/${it.video_key}/hqdefault.jpg` : "", meta: `#${i + 1}`, tag: `${mins(it.duration)} daqiqa`,
      title: it.title, actions: `<a class="btn btn-block" href="/v/${esc(it.id)}" target="_blank" rel="noopener">Ko'rish</a>`,
    })).join("");
  }
  async function loadPayments() {
    const r = await api("/api/user/payments"); const rows = (r.data && r.data.payments) || [];
    if (!rows.length) return;
    const ST = { paid: '<span class="ok">To\'langan</span>', review: "Tekshirilmoqda", pending: "Kutilmoqda", prepared: "Kutilmoqda", cancelled: "Bekor qilingan", rejected: "Rad etilgan" };
    $("payRows").innerHTML = rows.map((p) => `<tr><td>${esc(fmtDate(p.created_at))}</td><td>${esc(p.plan_name)} (${p.provider === "click" ? "Click" : "Bot"})</td><td>${money(p.amount)} so'm</td><td>${ST[p.status] || esc(p.status)}</td></tr>`).join("");
  }

  /* ---------- ulash ---------- */
  document.addEventListener("click", (e) => {
    const t = e.target;
    const plan = t.closest("[data-plan]"); if (plan) { buy(plan.dataset.plan); return; }
    const cp = t.closest("[data-copy]"); if (cp) { copy(location.origin + "/d/" + cp.dataset.copy, "Havola nusxalandi: ochgan odam videoni ko'radi."); return; }
    const fu = t.closest("[data-focus-url]"); if (fu) { e.preventDefault(); focusUrl(); return; }
    if (t.closest("[data-close]")) closeMenu();
    if (!t.closest(".auth")) closeMenu();
  });
  $("rCopy").addEventListener("click", () => { const id = $("rCopy").dataset.id; if (id) copy(location.origin + "/d/" + id, "Havola nusxalandi: ochgan odam videoni ko'radi."); });
  $("rSegsCopy").addEventListener("click", () => { if ($("rSegs")._text) copy($("rSegs")._text, "Tarjima matni nusxalandi"); });
  $("rAgain").addEventListener("click", () => { $("result").classList.add("hidden"); $("youtubeUrl").value = ""; focusUrl(); });
  $("loginBtn").addEventListener("click", startLogin);
  $("lmClose").addEventListener("click", stopLogin);
  $("loginModal").addEventListener("click", (e) => { if (e.target === $("loginModal")) stopLogin(); });
  $("loginModal").addEventListener("keydown", (e) => {
    if (e.key !== "Tab") return;
    const f = [...$("loginModal").querySelectorAll("a[href],button")].filter((el) => el.offsetParent !== null);
    if (!f.length) return;
    const first = f[0], last = f[f.length - 1];
    if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  });
  $("userBtn").addEventListener("click", () => { const open = $("userMenu").classList.toggle("hidden") === false; $("userBtn").setAttribute("aria-expanded", String(open)); });
  $("logoutBtn").addEventListener("click", logout);
  $("refCopy").addEventListener("click", () => { if ($("refLink").value) copy($("refLink").value, "Havola nusxalandi: do'stingizga yuboring"); });
  $("dubForm").addEventListener("submit", submit);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") { stopLogin(); closeMenu(); } });

  (async function init() {
    try { cfg = await (await fetch("/api/config")).json(); } catch (e) {}
    const b = bot();
    $("botLink").href = `https://t.me/${b}`; $("botLink").textContent = "@" + b;
    $("partnerBtn").href = `https://t.me/${b}?start=hamkor`; $("topBot").href = `https://t.me/${b}?start=top10`;
    try { const w = await (await fetch("/api/partner/stats")).json(); if (w.waitlist != null) $("wlCount").textContent = `${w.waitlist} kishi`; } catch (e) {}
    const q = new URLSearchParams(location.search).get("v");
    if (q) $("youtubeUrl").value = q;
    renderPlans(); loadMe(); loadTop();
  })();
})();
