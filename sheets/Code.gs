// Google Sheets -> Kengaytmalar -> Apps Script ga qo'ying. SECRET ni Railway'dagi SHEETS_SECRET bilan bir xil qiling.
const SECRET = 'BU_YERGA_UZUN_MAXFIY_SOZ';
const GOAL = 1000; // fevralgacha foydalanuvchi maqsadi
const HEAD = ['Yangi user', 'Faol', 'Havola', 'Tayyor video', 'Xato', 'Limitga yetdi', "To'lov", "Tushum (so'm)"];

function doPost(e) {
  const body = JSON.parse(e.postData.contents);
  if (body.secret !== SECRET) return ContentService.createTextOutput('forbidden');
  const lock = LockService.getScriptLock();
  lock.waitLock(20000);
  try {
    const book = SpreadsheetApp.getActiveSpreadsheet();
    if (body.rows && body.rows.length) {
      const sheet = book.getSheetByName('Harakatlar') || book.insertSheet('Harakatlar');
      if (sheet.getLastRow() === 0) sheet.appendRow(['Vaqt', 'Telegram ID', 'Ism', 'Harakat', 'Maqsad', 'Tafsilot']);
      sheet.getRange(sheet.getLastRow() + 1, 1, body.rows.length, 6).setValues(body.rows);
    }
    if (body.stats) {
      writeTab(book, 'Oylik', ['Oy'].concat(HEAD), body.stats.monthly);
      writeTab(book, 'Kunlik', ['Sana'].concat(HEAD), body.stats.daily);
      writeTab(book, 'Manba', ['Oy', 'Manba', 'Yangi user'], body.stats.sources);
      PropertiesService.getScriptProperties().setProperty('updated', body.stats.updated);
      addChart(book.getSheetByName('Oylik'));
      const users = body.stats.users;
      if (users && users.length) writeTab(book, 'Foydalanuvchilar', users[0], users.slice(1));
    }
  } finally {
    lock.releaseLock();
  }
  return ContentService.createTextOutput('ok');
}

function writeTab(book, name, head, rows) {
  const sheet = book.getSheetByName(name) || book.insertSheet(name);
  const table = [head].concat(rows);
  if (sheet.getMaxRows() < table.length) sheet.insertRowsAfter(sheet.getMaxRows(), table.length - sheet.getMaxRows());
  if (sheet.getMaxColumns() < head.length) sheet.insertColumnsAfter(sheet.getMaxColumns(), head.length - sheet.getMaxColumns());
  sheet.getRange(1, 1, sheet.getMaxRows(), head.length).clearContent();
  const range = sheet.getRange(1, 1, table.length, head.length);
  range.setNumberFormat('@'); // sana va matnlar o'zgarmasin, formula ishlamasin
  range.setValues(table);
  sheet.getRange(1, 1, 1, head.length).setFontWeight('bold').setBackground('#0369A1').setFontColor('#FFFFFF');
  sheet.setFrozenRows(1);
}

function addChart(sheet) {
  if (sheet.getCharts().length) return;
  sheet.insertChart(sheet.newChart().asColumnChart()
    .addRange(sheet.getRange('A1:B37')).setNumHeaders(1)
    .setOption('title', 'Oylik yangi foydalanuvchilar').setPosition(2, 11, 0, 0).build());
}

// Dashboard sayti: faqat jadval egasi (siz) ocha oladi.
function doGet() {
  const me = Session.getEffectiveUser().getEmail();
  const visitor = Session.getActiveUser().getEmail();
  if (!visitor || visitor !== me) return HtmlService.createHtmlOutput('Sahifa topilmadi.');
  const book = SpreadsheetApp.getActiveSpreadsheet();
  return HtmlService.createHtmlOutput(page(readTab(book, 'Oylik'), readTab(book, 'Kunlik'), readTab(book, 'Manba'),
      PropertiesService.getScriptProperties().getProperty('updated') || '') +
      usersBlock(book))
    .setTitle('Tilmochbek paneli').addMetaTag('viewport', 'width=device-width, initial-scale=1');
}

function readTab(book, name) {
  const sheet = book.getSheetByName(name);
  return sheet && sheet.getLastRow() > 1 ? sheet.getDataRange().getDisplayValues().slice(1).filter(r => r[0]) : [];
}

function esc(v) {
  return String(v).replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
}

function num(v) { return Number(String(v).replace(/[^0-9.-]/g, '')) || 0; }

function fmt(n) { return String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ' '); }

function bars(items) {
  const max = Math.max.apply(null, items.map(i => i[1]).concat([1]));
  return items.map(i => '<div class="bar"><span>' + esc(i[0]) + '</span><i style="width:' + Math.round(i[1] / max * 60) +
    '%"></i><b>' + fmt(i[1]) + '</b></div>').join('') || '<p>Ma\'lumot yo\'q</p>';
}

function page(monthly, daily, sources, updated) {
  const total = monthly.reduce((a, r) => a + num(r[1]), 0);
  const months = monthly.map(r => r[0]).reverse();
  const sections = months.map((m, idx) => {
    const row = monthly.filter(r => r[0] === m)[0];
    const days = daily.filter(r => r[0].indexOf(m) === 0);
    return '<section id="m' + m + '"' + (idx ? ' hidden' : '') + '><div class="cards">' +
      HEAD.map((h, i) => '<div class="card"><small>' + esc(h) + '</small><strong>' + fmt(num(row[i + 1])) + '</strong></div>').join('') +
      '</div><h2>Yangi userlar (kunlik)</h2><div class="box">' + bars(days.map(r => [r[0].slice(5), num(r[1])])) +
      '</div><h2>Qayerdan kelyapti</h2><div class="box">' +
      bars(sources.filter(r => r[0] === m).map(r => [r[1], num(r[2])]).sort((a, b) => b[1] - a[1])) +
      '</div><h2>Kunlar bo\'yicha</h2><div class="box scroll"><table><tr><th>Sana</th>' +
      HEAD.map(h => '<th>' + esc(h) + '</th>').join('') + '</tr>' +
      days.slice().reverse().map(r => '<tr>' + r.map(v => '<td>' + esc(v) + '</td>').join('') + '</tr>').join('') +
      '</table></div></section>';
  }).join('');
  return '<!DOCTYPE html><meta name="robots" content="noindex,nofollow">' +
    '<link href="https://fonts.googleapis.com/css2?family=Montserrat:wght@400;600;800&display=swap" rel="stylesheet">' +
    '<style>body{font-family:Montserrat,sans-serif;background:#F8FAFC;color:#0F172A;margin:0 auto;max-width:960px;padding:16px}' +
    'h1{color:#0369A1;margin:0}h2{font-size:15px;margin:24px 0 8px}small,p{color:#64748B}' +
    '.box,.card{background:#fff;border:1px solid #E2E8F0;border-radius:12px;padding:14px}' +
    '.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:10px;margin-top:12px}' +
    '.card strong{display:block;font-size:24px;margin-top:4px}.goal{height:12px;background:#E2E8F0;border-radius:6px;overflow:hidden}' +
    '.goal i{display:block;height:100%;background:#0369A1}select{font:inherit;padding:6px 10px;border-radius:8px;border:1px solid #E2E8F0}' +
    '.bar{display:flex;align-items:center;gap:8px;font-size:12px;margin:4px 0}.bar span{width:90px}.bar i{height:12px;background:#38BDF8;border-radius:4px}' +
    '.scroll{overflow-x:auto}table{border-collapse:collapse;font-size:12px;width:100%}td,th{padding:6px;border-bottom:1px solid #F1F5F9;text-align:right;white-space:nowrap}</style>' +
    '<h1>Tilmochbek paneli</h1><p>Yangilangan: ' + esc(updated || "hali ma'lumot kelmagan") + '</p>' +
    '<div class="box"><b>Jami: ' + fmt(total) + ' / ' + fmt(GOAL) + ' user</b><div class="goal"><i style="width:' +
    Math.min(100, Math.round(total / GOAL * 100)) + '%"></i></div></div>' +
    (months.length ? '<p>Oy: <select onchange="document.querySelectorAll(\'section\').forEach(s=>s.hidden=s.id!==\'m\'+this.value)">' +
      months.map(m => '<option>' + esc(m) + '</option>').join('') + '</select></p>' : '') + sections;
}

// /feed faylidagi foydalanuvchilar: qidiruv, qatorni bossangiz butun tarixi ochiladi.
function usersBlock(book) {
  const sheet = book.getSheetByName('Foydalanuvchilar');
  const data = sheet && sheet.getLastRow() > 1 ? sheet.getDataRange().getDisplayValues().filter(r => r[0]) : [];
  const excel = book.getUrl().replace(/\/edit.*$/, '') + '/export?format=xlsx';
  const json = JSON.stringify(data.map(r => r.map(v => String(v).slice(-4000)))).replace(/</g, '\\u003c');
  return '<h2>Foydalanuvchilar (' + Math.max(data.length - 1, 0) + ')</h2>' +
    '<p><a href="' + esc(excel) + '" target="_blank">⬇ Excel yuklab olish</a></p>' +
    '<input id="q" placeholder="Ism, username yoki ID" style="font:inherit;padding:8px;border:1px solid #E2E8F0;border-radius:8px;width:100%;box-sizing:border-box">' +
    '<div class="box scroll" style="margin-top:8px"><table id="users"></table></div><div id="one" class="box" hidden style="margin-top:8px;font-size:12px;white-space:pre-wrap;word-break:break-word"></div>' +
    '<script>(function(){var D=' + json + ',t=document.getElementById("users"),one=document.getElementById("one");' +
    'if(D.length<2){t.textContent="Ma\'lumot hali kelmagan";return}var H=D[0];' +
    'var show=["Ism","Username","Birinchi kirgan","Manba","Oxirgi faollik","Muvaffaqiyatli","To\'lagan, so\'m","Hamkorlikka yozilgan"].map(function(n){return H.indexOf(n)}).filter(function(i){return i>=0});' +
    'function row(v,tag){var tr=document.createElement("tr");show.forEach(function(i){var c=document.createElement(tag);c.textContent=v[i];tr.appendChild(c)});return tr}' +
    'function draw(q){t.textContent="";t.appendChild(row(H,"th"));D.slice(1).filter(function(r){return !q||r.slice(0,5).join(" ").toLowerCase().indexOf(q)>=0}).slice(0,200).forEach(function(r){' +
    'var tr=row(r,"td");tr.style.cursor="pointer";tr.onclick=function(){one.hidden=false;one.textContent=H.map(function(h,i){return r[i]?h+": "+r[i]:""}).filter(Boolean).join("\\n");one.scrollIntoView()};t.appendChild(tr)})}' +
    'document.getElementById("q").oninput=function(){draw(this.value.toLowerCase())};draw("")})();</scr' + 'ipt>';
}
