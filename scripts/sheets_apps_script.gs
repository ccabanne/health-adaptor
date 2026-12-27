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
 *      SHEET_NAME          = Sheet1   (optional; defaults to Sheet1)
 * 4. Click Deploy -> New deployment (or Manage deployments -> Edit -> New version) -> Type: Web app
 *      Execute as: Me
 *      Who has access: Anyone
 * 5. Copy the Web app URL into SHEETS_WEBHOOK_URL in Vercel.
 * 6. (Optional) To enable the automated Sunday 9 PM digest email:
 *      Select `installSundayTrigger` in the function dropdown above and click Run once.
 */

var CHECK_TAIL_ROWS = 30;
var DIGEST_READ_LIMIT = 60;
var ISO_DATE_RE_ = /^\d{4}-\d{2}-\d{2}$/;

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
      try {
        sendDigestEmail_(payload.to, payload.subject, payload.body_text, payload.body_html);
        return jsonResponse_({ ok: true });
      } catch (mailErr) {
        return jsonResponse_({ ok: false, error: String(mailErr.message || mailErr) });
      }
    }

    if (payload.action === "append_digest") {
      try {
        appendDigestRow_(ss, payload.digest_sheet_name, payload.digest_headers, payload.row);
        return jsonResponse_({ ok: true });
      } catch (archErr) {
        return jsonResponse_({ ok: false, error: String(archErr.message || archErr) });
      }
    }

    if (payload.action === "finalize_digest") {
      var emailSent = false;
      var emailError = null;
      var digestArchived = false;
      var digestError = null;

      try {
        sendDigestEmail_(payload.to, payload.subject, payload.body_text, payload.body_html);
        emailSent = true;
      } catch (finMailErr) {
        emailError = String(finMailErr.message || finMailErr);
      }

      try {
        appendDigestRow_(ss, payload.digest_sheet_name, payload.digest_headers, payload.row);
        digestArchived = true;
      } catch (finArchErr) {
        digestError = String(finArchErr.message || finArchErr);
      }

      return jsonResponse_({
        ok: emailSent || digestArchived,
        email_sent: emailSent,
        email_error: emailError,
        digest_archived: digestArchived,
        digest_error: digestError,
      });
    }

    var sheetName = (payload.sheet_name || "Sheet1").trim();
    var sheet = ss.getSheetByName(sheetName);
    if (!sheet) {
      return jsonResponse_({ ok: false, error: "Sheet tab not found: " + sheetName });
    }

    if (payload.action === "check") {
      var target = String(payload.date || "").trim();
      var alreadyLogged = checkDateLogged_(ss, sheet, target);
      return jsonResponse_({ ok: true, already_logged: alreadyLogged });
    }

    if (payload.action === "read") {
      var table = readTailRows_(sheet, payload.limit || DIGEST_READ_LIMIT);
      return jsonResponse_({ ok: true, headers: table.headers, rows: table.rows });
    }

    if (payload.action === "append") {
      if (!Array.isArray(payload.row) || payload.row.length === 0) {
        return jsonResponse_({ ok: false, error: "Missing row values" });
      }
      if (Array.isArray(payload.headers) && payload.headers.length > 0) {
        ensureHeaders_(sheet, payload.headers, payload.header_notes);
      }
      sheet.appendRow(payload.row);
      return jsonResponse_({ ok: true });
    }

    return jsonResponse_({ ok: false, error: "Unknown action: " + payload.action });
  } catch (err) {
    return jsonResponse_({ ok: false, error: String(err) });
  }
}

/**
 * O(1) tail-window reverse scan for duplicate date detection.
 * - Reads only the last CHECK_TAIL_ROWS (30) rows from column A.
 * - Hoists ss.getSpreadsheetTimeZone() at most ONCE outside the loop (never per row).
 * - Falls back to server-side TextFinder only when checking a backdated date older than the tail.
 */
function checkDateLogged_(ss, sheet, target) {
  if (!target) {
    return false;
  }
  var lastRow = sheet.getLastRow();
  if (lastRow < 2) {
    return false;
  }

  var startRow = Math.max(2, lastRow - CHECK_TAIL_ROWS + 1);
  var numRows = lastRow - startRow + 1;
  var colA = sheet.getRange(startRow, 1, numRows, 1).getValues();
  var tz = null;
  var oldestTailDate = "";

  for (var i = colA.length - 1; i >= 0; i--) {
    var cellVal = colA[i][0];
    var cellStr;
    if (cellVal instanceof Date) {
      if (tz === null) {
        tz = ss.getSpreadsheetTimeZone();
      }
      cellStr = Utilities.formatDate(cellVal, tz, "yyyy-MM-dd");
    } else {
      cellStr = String(cellVal == null ? "" : cellVal).trim();
    }

    if (cellStr === target) {
      return true;
    }

    if (ISO_DATE_RE_.test(cellStr)) {
      if (!oldestTailDate || cellStr < oldestTailDate) {
        oldestTailDate = cellStr;
      }
    }
  }

  // Only search earlier rows when target predates the tail window (or tail had no valid ISO dates).
  if (startRow > 2 && (!oldestTailDate || target < oldestTailDate)) {
    var match = sheet
      .getRange(2, 1, startRow - 2, 1)
      .createTextFinder(target)
      .matchEntireCell(true)
      .findPrevious();
    return match !== null;
  }

  return false;
}

function readTailRows_(sheet, limit) {
  var maxRows = Number(limit || DIGEST_READ_LIMIT);
  if (!isFinite(maxRows) || maxRows < 1) {
    maxRows = DIGEST_READ_LIMIT;
  }
  var lastR = sheet.getLastRow();
  var lastC = sheet.getLastColumn();
  if (lastR === 0 || lastC === 0) {
    return { headers: [], rows: [] };
  }
  var headerRow = sheet.getRange(1, 1, 1, lastC).getDisplayValues()[0];
  var dataRows = [];
  if (lastR >= 2) {
    var startRow = Math.max(2, lastR - maxRows + 1);
    var numRows = lastR - startRow + 1;
    dataRows = sheet.getRange(startRow, 1, numRows, lastC).getDisplayValues();
  }
  return { headers: headerRow, rows: dataRows };
}

function sendDigestEmail_(to, subject, bodyText, bodyHtml) {
  var recipient = String(to || "").trim();
  var subj = String(subject || "Daily Reflection Weekly Digest").trim();
  var text = String(bodyText || "");
  var html = String(bodyHtml || "");
  if (!recipient || (!text && !html)) {
    throw new Error("Missing email recipient or body");
  }
  var mailOpts = { to: recipient, subject: subj, body: text };
  if (html) {
    mailOpts.htmlBody = html;
  }
  MailApp.sendEmail(mailOpts);
}

function appendDigestRow_(ss, digestSheetName, digestHeaders, row) {
  var digestName = String(digestSheetName || "Digests").trim() || "Digests";
  if (!Array.isArray(row) || row.length === 0) {
    throw new Error("Missing digest row values");
  }
  var digestSheet = ss.getSheetByName(digestName);
  if (!digestSheet) {
    digestSheet = ss.insertSheet(digestName);
  }
  if (Array.isArray(digestHeaders) && digestHeaders.length > 0) {
    ensureHeaders_(digestSheet, digestHeaders);
  }
  digestSheet.appendRow(row);
}

/**
 * Push-pull weekly digest trigger:
 * 1. Reads the last 60 rows locally from Sheet1 (0 HTTP hops).
 * 2. POSTs rows + local_delivery:true to Vercel /api/digest/weekly (1 HTTP round-trip total).
 * 3. Sends email via MailApp and archives digest_row locally in Digests tab (0 webhook boomerangs).
 */
function sendWeeklyDigest() {
  var props = PropertiesService.getScriptProperties();
  var baseUrl = (props.getProperty("APP_BASE_URL") || "").replace(/\/+$/, "");
  var cronSecret = props.getProperty("DIGEST_CRON_SECRET") || "";
  if (!baseUrl || !cronSecret) {
    throw new Error("Set APP_BASE_URL and DIGEST_CRON_SECRET in Script Properties first.");
  }

  var ss = SpreadsheetApp.getActiveSpreadsheet();
  var sheetName = (props.getProperty("SHEET_NAME") || "Sheet1").trim() || "Sheet1";
  var sheet = ss.getSheetByName(sheetName) || ss.getSheets()[0];
  if (!sheet) {
    throw new Error("Sheet tab not found: " + sheetName);
  }

  var table = readTailRows_(sheet, DIGEST_READ_LIMIT);
  var allRows = table.headers.length > 0 ? [table.headers].concat(table.rows) : [];

  var resp = UrlFetchApp.fetch(baseUrl + "/api/digest/weekly", {
    method: "post",
    headers: { Authorization: "Bearer " + cronSecret },
    contentType: "application/json",
    payload: JSON.stringify({
      rows: allRows,
      local_delivery: true,
    }),
    muteHttpExceptions: true,
  });

  var statusCode = resp.getResponseCode();
  var respText = resp.getContentText();
  Logger.log("Weekly digest HTTP " + statusCode + ": " + respText);

  if (statusCode < 200 || statusCode >= 300) {
    throw new Error("Weekly digest request failed with HTTP " + statusCode + ": " + respText);
  }

  var data;
  try {
    data = JSON.parse(respText);
  } catch (parseErr) {
    throw new Error("Weekly digest returned invalid JSON: " + respText);
  }

  if (!data || data.ok === false) {
    throw new Error("Weekly digest failed: " + (data && data.error ? data.error : respText));
  }

  if (data.local_delivery) {
    var deliveryErrors = [];

    try {
      sendDigestEmail_(data.to, data.subject, data.body_text, data.body_html);
    } catch (mailErr) {
      deliveryErrors.push("Email failed: " + String(mailErr.message || mailErr));
    }

    try {
      appendDigestRow_(
        ss,
        data.digest_sheet_name || "Digests",
        data.digest_headers || [],
        data.digest_row
      );
    } catch (archErr) {
      deliveryErrors.push("Archive failed: " + String(archErr.message || archErr));
    }

    if (deliveryErrors.length > 0) {
      var errMsg = "Weekly digest local delivery failed: " + deliveryErrors.join("; ");
      Logger.log(errMsg);
      throw new Error(errMsg);
    }
    Logger.log("Weekly digest emailed and archived locally.");
  }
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

function applyNotesToSpan_(sheet, startColZeroBased, notesSlice) {
  if (!Array.isArray(notesSlice) || notesSlice.length === 0) {
    return;
  }
  var range = sheet.getRange(1, startColZeroBased + 1, 1, notesSlice.length);
  if (typeof range.setNotes === "function") {
    range.setNotes([notesSlice]);
  }
}

function ensureHeaders_(sheet, headers, headerNotes) {
  var width = headers.length;
  var hasNotes = Array.isArray(headerNotes) && headerNotes.length === width;
  var maxCols = typeof sheet.getMaxColumns === "function" ? sheet.getMaxColumns() : width;
  if (maxCols < width && typeof sheet.insertColumnsAfter === "function") {
    sheet.insertColumnsAfter(maxCols, width - maxCols);
  }
  var lastRow = sheet.getLastRow();
  if (lastRow === 0) {
    sheet.getRange(1, 1, 1, width).setValues([headers]);
    if (hasNotes) {
      applyNotesToSpan_(sheet, 0, headerNotes);
    }
    return;
  }

  var firstRow = sheet.getRange(1, 1, 1, width).getValues()[0];
  var trimmed = firstRow.map(function (v) { return String(v == null ? "" : v).trim(); });

  var allEmpty = trimmed.every(function (v) { return v === ""; });
  if (allEmpty) {
    sheet.getRange(1, 1, 1, width).setValues([headers]);
    if (hasNotes) {
      applyNotesToSpan_(sheet, 0, headerNotes);
    }
    return;
  }

  if (trimmed[0].toLowerCase() === "date") {
    var runs = [];
    var runStart = -1;
    for (var i = 0; i < width; i++) {
      var isMissing = i >= trimmed.length || trimmed[i] === "";
      if (isMissing && runStart === -1) {
        runStart = i;
      } else if (!isMissing && runStart !== -1) {
        runs.push([runStart, i]);
        runStart = -1;
      }
    }
    if (runStart !== -1) {
      runs.push([runStart, width]);
    }
    if (runs.length === 0) {
      return;
    }
    for (var r = 0; r < runs.length; r++) {
      var s = runs[r][0];
      var e = runs[r][1];
      sheet.getRange(1, s + 1, 1, e - s).setValues([headers.slice(s, e)]);
      if (hasNotes) {
        applyNotesToSpan_(sheet, s, headerNotes.slice(s, e));
      }
    }
    return;
  }

  sheet.insertRowBefore(1);
  sheet.getRange(1, 1, 1, width).setValues([headers]);
  if (hasNotes) {
    applyNotesToSpan_(sheet, 0, headerNotes);
  }
}

function jsonResponse_(obj) {
  return ContentService
    .createTextOutput(JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}
