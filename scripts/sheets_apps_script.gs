/**
 * Daily Reflection Helper — Zero-OAuth Google Sheets Webhook & Weekly Digest Trigger
 *
 * Setup:
 * 1. Open your Google Sheet -> Extensions -> Apps Script.
 * 2. Paste this entire script and save.
 * 3. Click Project Settings (gear icon) -> Script Properties -> Add script properties:
 *      WEBHOOK_SECRET      = <same value as SHEETS_WEBHOOK_SECRET in Vercel>
 *      APP_BASE_URL        = https://health-adaptor.vercel.app
 *      DIGEST_CRON_SECRET  = <same value as DIGEST_CRON_SECRET in Vercel>
 * 4. Click Deploy -> New deployment (or Manage deployments -> Edit -> New version) -> Type: Web app
 *      Execute as: Me
 *      Who has access: Anyone
 * 5. Copy the Web app URL into SHEETS_WEBHOOK_URL in Vercel.
 * 6. (Optional) To enable the automated Sunday 9 PM digest email:
 *      Select `installSundayTrigger` in the function dropdown above and click Run once.
 */

function doPost(e) {
  try {
    var raw = e && e.postData && e.postData.contents ? e.postData.contents : "{}";
    var payload = JSON.parse(raw);

    var expectedSecret = PropertiesService.getScriptProperties().getProperty("WEBHOOK_SECRET") || "";
    if (!expectedSecret || payload.secret !== expectedSecret) {
      return jsonResponse_({ ok: false, error: "Unauthorized" });
    }

    var ss = SpreadsheetApp.getActiveSpreadsheet();

    if (payload.action === "send_email") {
      var to = String(payload.to || "").trim();
      var subject = String(payload.subject || "Daily Reflection Weekly Digest").trim();
      var bodyText = String(payload.body_text || "");
      var bodyHtml = String(payload.body_html || "");
      if (!to || (!bodyText && !bodyHtml)) {
        return jsonResponse_({ ok: false, error: "Missing email recipient or body" });
      }
      var mailOpts = { to: to, subject: subject, body: bodyText };
      if (bodyHtml) {
        mailOpts.htmlBody = bodyHtml;
      }
      MailApp.sendEmail(mailOpts);
      return jsonResponse_({ ok: true });
    }

    if (payload.action === "append_digest") {
      var digestName = String(payload.digest_sheet_name || "Digests").trim() || "Digests";
      var digestSheet = ss.getSheetByName(digestName);
      if (!digestSheet) {
        digestSheet = ss.insertSheet(digestName);
      }
      if (Array.isArray(payload.digest_headers) && payload.digest_headers.length > 0) {
        ensureHeaders_(digestSheet, payload.digest_headers);
      }
      if (!Array.isArray(payload.row) || payload.row.length === 0) {
        return jsonResponse_({ ok: false, error: "Missing digest row values" });
      }
      digestSheet.appendRow(payload.row);
      return jsonResponse_({ ok: true });
    }

    var sheetName = (payload.sheet_name || "Sheet1").trim();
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

    if (payload.action === "read") {
      var limit = Number(payload.limit || 60);
      if (!isFinite(limit) || limit < 1) limit = 60;
      var lastR = sheet.getLastRow();
      var lastC = sheet.getLastColumn();
      if (lastR === 0 || lastC === 0) {
        return jsonResponse_({ ok: true, headers: [], rows: [] });
      }
      var headerRow = sheet.getRange(1, 1, 1, lastC).getDisplayValues()[0];
      var dataRows = [];
      if (lastR >= 2) {
        var startRow = Math.max(2, lastR - limit + 1);
        var numRows = lastR - startRow + 1;
        dataRows = sheet.getRange(startRow, 1, numRows, lastC).getDisplayValues();
      }
      return jsonResponse_({ ok: true, headers: headerRow, rows: dataRows });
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

function sendWeeklyDigest() {
  var props = PropertiesService.getScriptProperties();
  var baseUrl = (props.getProperty("APP_BASE_URL") || "").replace(/\/+$/, "");
  var cronSecret = props.getProperty("DIGEST_CRON_SECRET") || "";
  if (!baseUrl || !cronSecret) {
    throw new Error("Set APP_BASE_URL and DIGEST_CRON_SECRET in Script Properties first.");
  }
  var resp = UrlFetchApp.fetch(baseUrl + "/api/digest/weekly", {
    method: "post",
    headers: { Authorization: "Bearer " + cronSecret },
    contentType: "application/json",
    payload: "{}",
    muteHttpExceptions: true,
  });
  Logger.log("Weekly digest HTTP " + resp.getResponseCode() + ": " + resp.getContentText());
}

function installSundayTrigger() {
  var triggers = ScriptApp.getProjectTriggers();
  for (var i = 0; i < triggers.length; i++) {
    if (triggers[i].getHandlerFunction() === "sendWeeklyDigest") {
      ScriptApp.deleteTrigger(triggers[i]);
    }
  }
  ScriptApp.newTrigger("sendWeeklyDigest")
    .timeBased()
    .everyWeeks(1)
    .onWeekDay(ScriptApp.WeekDay.SUNDAY)
    .atHour(21)
    .create();
  Logger.log("Installed weekly Sunday 9 PM trigger for sendWeeklyDigest.");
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
