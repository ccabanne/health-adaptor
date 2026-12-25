/**
 * Daily Reflection Helper — Zero-OAuth Google Sheets Webhook
 *
 * Setup:
 * 1. Open your Google Sheet -> Extensions -> Apps Script.
 * 2. Paste this entire script and save.
 * 3. Click Project Settings (gear icon) -> Script Properties -> Add script property:
 *      Name:  WEBHOOK_SECRET
 *      Value: <same random value as SHEETS_WEBHOOK_SECRET in Vercel>
 * 4. Click Deploy -> New deployment -> Type: Web app
 *      Execute as: Me
 *      Who has access: Anyone
 * 5. Copy the Web app URL into SHEETS_WEBHOOK_URL in Vercel.
 */

function doPost(e) {
  try {
    var raw = e && e.postData && e.postData.contents ? e.postData.contents : "{}";
    var payload = JSON.parse(raw);

    var expectedSecret = PropertiesService.getScriptProperties().getProperty("WEBHOOK_SECRET") || "";
    if (!expectedSecret || payload.secret !== expectedSecret) {
      return jsonResponse_({ ok: false, error: "Unauthorized" });
    }

    var sheetName = (payload.sheet_name || "Sheet1").trim();
    var ss = SpreadsheetApp.getActiveSpreadsheet();
    var sheet = ss.getSheetByName(sheetName);
    if (!sheet) {
      return jsonResponse_({ ok: false, error: "Sheet tab not found: " + sheetName });
    }

    if (Array.isArray(payload.headers) && payload.headers.length > 0) {
      ensureHeaders_(sheet, payload.headers);
    }

    if (payload.action === "check") {
      var target = String(payload.date || "").trim();
      var lastRow = sheet.getLastRow();
      var alreadyLogged = false;
      if (lastRow >= 2 && target) {
        var colA = sheet.getRange(2, 1, lastRow - 1, 1).getValues();
        for (var i = 0; i < colA.length; i++) {
          var cellVal = colA[i][0];
          var cellStr = cellVal instanceof Date
            ? Utilities.formatDate(cellVal, ss.getSpreadsheetTimeZone(), "yyyy-MM-dd")
            : String(cellVal).trim();
          if (cellStr === target) {
            alreadyLogged = true;
            break;
          }
        }
      }
      return jsonResponse_({ ok: true, already_logged: alreadyLogged });
    }

    if (payload.action === "append") {
      if (!Array.isArray(payload.row) || payload.row.length === 0) {
        return jsonResponse_({ ok: false, error: "Missing row values" });
      }
      sheet.appendRow(payload.row);
      return jsonResponse_({ ok: true });
    }

    return jsonResponse_({ ok: false, error: "Unknown action: " + payload.action });
  } catch (err) {
    return jsonResponse_({ ok: false, error: String(err) });
  }
}

function ensureHeaders_(sheet, headers) {
  var width = headers.length;
  var lastRow = sheet.getLastRow();
  if (lastRow === 0) {
    sheet.getRange(1, 1, 1, width).setValues([headers]);
    return;
  }

  var firstRow = sheet.getRange(1, 1, 1, width).getValues()[0];
  var trimmed = firstRow.map(function (v) { return String(v).trim(); });

  var matches = trimmed.length === width && headers.every(function (h, i) {
    return trimmed[i] === h;
  });
  if (matches) return;

  var allEmpty = trimmed.every(function (v) { return v === ""; });
  if (allEmpty || trimmed[0].toLowerCase() === "date") {
    sheet.getRange(1, 1, 1, width).setValues([headers]);
    return;
  }

  sheet.insertRowBefore(1);
  sheet.getRange(1, 1, 1, width).setValues([headers]);
}

function jsonResponse_(obj) {
  return ContentService
    .createTextOutput(JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}
