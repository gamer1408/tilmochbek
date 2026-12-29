// Google Sheets -> Kengaytmalar -> Apps Script ga qo'ying. SECRET ni Railway'dagi SHEETS_SECRET bilan bir xil qiling.
const SECRET = 'BU_YERGA_UZUN_MAXFIY_SOZ';

function doPost(e) {
  const body = JSON.parse(e.postData.contents);
  if (body.secret !== SECRET) return ContentService.createTextOutput('forbidden');
  const lock = LockService.getScriptLock();
  lock.waitLock(20000);
  try {
    const book = SpreadsheetApp.getActiveSpreadsheet();
    const sheet = book.getSheetByName('Harakatlar') || book.insertSheet('Harakatlar');
    if (sheet.getLastRow() === 0) sheet.appendRow(['Vaqt', 'Telegram ID', 'Ism', 'Harakat', 'Maqsad', 'Tafsilot']);
    if (body.rows.length) sheet.getRange(sheet.getLastRow() + 1, 1, body.rows.length, 6).setValues(body.rows);
  } finally {
    lock.releaseLock();
  }
  return ContentService.createTextOutput('ok');
}
