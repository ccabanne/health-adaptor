from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

GS_PATH = Path(__file__).resolve().parent.parent / "scripts" / "sheets_apps_script.gs"


def _run_node_harness(script_js: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed in PATH")
    proc = subprocess.run(
        [node, "-e", script_js, str(GS_PATH)],
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert proc.returncode == 0, f"Node harness failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    return json.loads(proc.stdout)


def test_apps_script_static_invariants():
    src = GS_PATH.read_text(encoding="utf-8")
    # Timezone lookup must be guarded/hoisted, never called blindly per Date cell
    assert "if (tz === null)" in src
    assert "CHECK_TAIL_ROWS" in src
    assert "createTextFinder" in src
    assert "finalize_digest" in src
    assert "local_delivery: true" in src


def test_apps_script_check_o1_rpcs_tail_scan_and_backdated_fallback():
    harness = r"""
const fs = require("fs");
const vm = require("vm");
const gsCode = fs.readFileSync(process.argv[process.argv.length - 1], "utf8");

function fmtYmd(d) {
  return `${d.getUTCFullYear()}-${String(d.getUTCMonth()+1).padStart(2,"0")}-${String(d.getUTCDate()).padStart(2,"0")}`;
}
function isDateObj(v) { return Object.prototype.toString.call(v) === "[object Date]"; }

function setup(numRows, useStrings) {
  const stats = {
    getLastRow: 0, getLastColumn: 0, getValues: 0, getDisplayValues: 0,
    setValues: 0, tz: 0, textFinder: 0, appendRow: 0, cellsRead: 0,
  };
  let rows = [];
  let dateStrings = [];

  function makeRange(sheetRows, dStrs, sr, sc, nr, nc) {
    return {
      getValues() {
        stats.getValues++;
        stats.cellsRead += nr * nc;
        const out = [];
        for (let r = 0; r < nr; r++) {
          const row = sheetRows[sr - 1 + r] || [];
          const slice = [];
          for (let c = 0; c < nc; c++) slice.push(row[sc - 1 + c] === undefined ? "" : row[sc - 1 + c]);
          out.push(slice);
        }
        return out;
      },
      getDisplayValues() {
        stats.getDisplayValues++;
        stats.cellsRead += nr * nc;
        const out = [];
        for (let r = 0; r < nr; r++) {
          const idx = sr - 1 + r;
          const row = sheetRows[idx] || [];
          const slice = [];
          for (let c = 0; c < nc; c++) {
            const v = row[sc - 1 + c];
            slice.push(isDateObj(v) ? (dStrs[idx] || fmtYmd(v)) : String(v == null ? "" : v));
          }
          out.push(slice);
        }
        return out;
      },
      setValues(vals) {
        stats.setValues++;
        for (let r = 0; r < vals.length; r++) {
          const idx = sr - 1 + r;
          if (!sheetRows[idx]) sheetRows[idx] = [];
          for (let c = 0; c < vals[r].length; c++) sheetRows[idx][sc - 1 + c] = vals[r][c];
        }
      },
      createTextFinder(q) {
        let entire = false;
        const f = {
          matchEntireCell(b) { entire = !!b; return f; },
          findPrevious() {
            stats.textFinder++;
            for (let r = nr - 1; r >= 0; r--) {
              const idx = sr - 1 + r;
              const row = sheetRows[idx] || [];
              for (let c = nc - 1; c >= 0; c--) {
                const v = row[sc - 1 + c];
                const s = isDateObj(v) ? (dStrs[idx] || fmtYmd(v)) : String(v == null ? "" : v);
                if (entire ? s === q : s.includes(q)) return { getRow: () => idx + 1 };
              }
            }
            return null;
          },
        };
        return f;
      },
    };
  }

  const sheet1 = {
    getLastRow() { stats.getLastRow++; return rows.length; },
    getLastColumn() { stats.getLastColumn++; return rows.length ? rows[0].length : 0; },
    getRange(r, c, nr, nc) { return makeRange(rows, dateStrings, r, c, nr, nc); },
    appendRow(r) { stats.appendRow++; rows.push(r); dateStrings.push(String(r[0] || "")); },
    insertRowBefore(idx) { rows.splice(idx - 1, 0, []); dateStrings.splice(idx - 1, 0, ""); },
  };
  const ss = {
    getSheetByName(n) { return n === "Sheet1" ? sheet1 : null; },
    getSheets() { return [sheet1]; },
    getSpreadsheetTimeZone() { stats.tz++; return "America/Los_Angeles"; },
  };
  const sandbox = {
    SpreadsheetApp: { getActiveSpreadsheet: () => ss },
    PropertiesService: { getScriptProperties: () => ({ getProperty: (k) => k === "WEBHOOK_SECRET" ? "sec" : null }) },
    Utilities: { formatDate: (d) => fmtYmd(d) },
    ContentService: {
      MimeType: { JSON: "json" },
      createTextOutput: (t) => ({ _t: t, setMimeType() { return this; }, getContent() { return this._t; } }),
    },
    MailApp: { sendEmail() {} },
    UrlFetchApp: { fetch() {} },
    Logger: { log() {} },
    ScriptApp: {},
  };
  const ctx = vm.createContext(sandbox);
  const RealmDate = vm.runInContext("Date", ctx);
  vm.runInContext(gsCode, ctx);

  rows = [["Date", "Notes"]];
  dateStrings = [""];
  const endMs = Date.UTC(2026, 11, 24, 8, 0, 0);
  for (let i = 0; i < numRows; i++) {
    const d = new RealmDate(endMs - (numRows - 1 - i) * 86400 * 1000);
    const ymd = fmtYmd(d);
    dateStrings.push(ymd);
    rows.push([useStrings ? ymd : d, "n" + i]);
  }
  const reset = () => { for (const k of Object.keys(stats)) stats[k] = 0; };
  const call = (payload) => JSON.parse(ctx.doPost({ postData: { contents: JSON.stringify(payload) } }).getContent());
  return { call, stats, reset, dateStrings };
}

const out = {};

// 1000-row Date sheet
const big = setup(1000, false);
big.reset();
out.morning = { res: big.call({ action: "check", secret: "sec", sheet_name: "Sheet1", date: "2026-12-25", headers: ["Date", "Notes"] }), stats: { ...big.stats } };

big.reset();
out.loggedLast = { res: big.call({ action: "check", secret: "sec", sheet_name: "Sheet1", date: "2026-12-24", headers: ["Date", "Notes"] }), stats: { ...big.stats } };

big.reset();
out.backdatedFound = { res: big.call({ action: "check", secret: "sec", sheet_name: "Sheet1", date: big.dateStrings[10], headers: ["Date", "Notes"] }), stats: { ...big.stats } };

big.reset();
out.backdatedMissing = { res: big.call({ action: "check", secret: "sec", sheet_name: "Sheet1", date: "2000-01-01", headers: ["Date", "Notes"] }), stats: { ...big.stats } };

big.reset();
out.readSkipHeaders = { res: big.call({ action: "read", secret: "sec", sheet_name: "Sheet1", limit: 10, headers: ["Date", "Notes"] }), stats: { ...big.stats } };

big.reset();
out.appendEnsuresHeaders = { res: big.call({ action: "append", secret: "sec", sheet_name: "Sheet1", headers: ["Date", "Notes"], row: ["2026-12-25", "hello"] }), stats: { ...big.stats } };

// String dates -> 0 tz RPCs
const strSheet = setup(100, true);
strSheet.reset();
out.stringDates = { res: strSheet.call({ action: "check", secret: "sec", sheet_name: "Sheet1", date: "2026-12-25" }), stats: { ...strSheet.stats } };

// Small sheet (<= 30 rows) -> never calls TextFinder even for old dates
const small = setup(10, false);
small.reset();
out.smallOldDate = { res: small.call({ action: "check", secret: "sec", sheet_name: "Sheet1", date: "2000-01-01" }), stats: { ...small.stats } };

console.log(JSON.stringify(out));
"""
    res = _run_node_harness(harness)

    # Morning check (not logged): O(1) tail read, at most 1 tz RPC, 0 TextFinder, 0 header checks!
    assert res["morning"]["res"] == {"ok": True, "already_logged": False}
    assert res["morning"]["stats"]["tz"] == 1
    assert res["morning"]["stats"]["textFinder"] == 0
    assert res["morning"]["stats"]["cellsRead"] == 30
    assert res["morning"]["stats"]["setValues"] == 0

    # Last row logged: O(1) tail read, 1 tz RPC, 0 TextFinder
    assert res["loggedLast"]["res"] == {"ok": True, "already_logged": True}
    assert res["loggedLast"]["stats"]["tz"] == 1
    assert res["loggedLast"]["stats"]["textFinder"] == 0
    assert res["loggedLast"]["stats"]["cellsRead"] == 30

    # Backdated date older than tail: falls back to single TextFinder RPC
    assert res["backdatedFound"]["res"] == {"ok": True, "already_logged": True}
    assert res["backdatedFound"]["stats"]["tz"] == 1
    assert res["backdatedFound"]["stats"]["textFinder"] == 1
    assert res["backdatedFound"]["stats"]["cellsRead"] == 30

    assert res["backdatedMissing"]["res"] == {"ok": True, "already_logged": False}
    assert res["backdatedMissing"]["stats"]["tz"] == 1
    assert res["backdatedMissing"]["stats"]["textFinder"] == 1

    # Read skips ensureHeaders_ (no getValues / setValues on row 1)
    assert res["readSkipHeaders"]["res"]["ok"] is True
    assert len(res["readSkipHeaders"]["res"]["rows"]) == 10
    assert res["readSkipHeaders"]["stats"]["getValues"] == 0
    assert res["readSkipHeaders"]["stats"]["setValues"] == 0

    # Append calls ensureHeaders_ (reads row 1 via getValues) and appends
    assert res["appendEnsuresHeaders"]["res"] == {"ok": True}
    assert res["appendEnsuresHeaders"]["stats"]["getValues"] == 1
    assert res["appendEnsuresHeaders"]["stats"]["appendRow"] == 1

    # Plain string dates -> ZERO getSpreadsheetTimeZone calls
    assert res["stringDates"]["res"] == {"ok": True, "already_logged": False}
    assert res["stringDates"]["stats"]["tz"] == 0

    # Small sheet (<= 30 rows) -> tail covers full sheet, never calls TextFinder
    assert res["smallOldDate"]["res"] == {"ok": True, "already_logged": False}
    assert res["smallOldDate"]["stats"]["textFinder"] == 0


def test_apps_script_send_weekly_digest_push_pull_and_failure_handling():
    harness = r"""
const fs = require("fs");
const vm = require("vm");
const gsCode = fs.readFileSync(process.argv[process.argv.length - 1], "utf8");

function runScenario(opts) {
  const sheets = {
    Sheet1: [
      ["Date", "Notes"],
      ["2026-12-23", "Day 1"],
      ["2026-12-24", "Day 2"],
    ],
  };
  const sentEmails = [];
  const fetchCalls = [];
  const logs = [];

  function makeSheet(name) {
    return {
      getLastRow() { return sheets[name].length; },
      getLastColumn() { return sheets[name].length ? sheets[name][0].length : 0; },
      getRange(sr, sc, nr, nc) {
        return {
          getValues() {
            const out = [];
            for (let r = 0; r < nr; r++) {
              const row = sheets[name][sr - 1 + r] || [];
              const slice = [];
              for (let c = 0; c < nc; c++) slice.push(row[sc - 1 + c] === undefined ? "" : row[sc - 1 + c]);
              out.push(slice);
            }
            return out;
          },
          getDisplayValues() {
            return this.getValues().map((r) => r.map((v) => String(v)));
          },
          setValues(vals) {
            for (let r = 0; r < vals.length; r++) {
              const idx = sr - 1 + r;
              if (!sheets[name][idx]) sheets[name][idx] = [];
              for (let c = 0; c < vals[r].length; c++) sheets[name][idx][sc - 1 + c] = vals[r][c];
            }
          },
        };
      },
      appendRow(row) { sheets[name].push(row); },
      insertRowBefore(idx) { sheets[name].splice(idx - 1, 0, []); },
    };
  }

  const ss = {
    getSheetByName(n) { return sheets[n] ? makeSheet(n) : null; },
    getSheets() { return Object.keys(sheets).map(makeSheet); },
    insertSheet(n) { sheets[n] = []; return makeSheet(n); },
    getSpreadsheetTimeZone() { return "America/Los_Angeles"; },
  };
  const props = {
    WEBHOOK_SECRET: "wh-sec",
    APP_BASE_URL: "https://health-adaptor.vercel.app/",
    DIGEST_CRON_SECRET: "cron-sec",
  };
  const sandbox = {
    SpreadsheetApp: { getActiveSpreadsheet: () => ss },
    PropertiesService: { getScriptProperties: () => ({ getProperty: (k) => props[k] || null }) },
    Utilities: { formatDate: () => "2026-12-24" },
    ContentService: {
      MimeType: { JSON: "json" },
      createTextOutput: (t) => ({ _t: t, setMimeType() { return this; }, getContent() { return this._t; } }),
    },
    MailApp: {
      sendEmail(mailOpts) {
        if (opts.failMail) throw new Error("Quota exceeded");
        sentEmails.push(mailOpts);
      },
    },
    UrlFetchApp: {
      fetch(url, params) {
        fetchCalls.push({ url, params });
        return {
          getResponseCode: () => opts.httpCode || 200,
          getContentText: () => JSON.stringify(opts.respBody),
        };
      },
    },
    Logger: { log(m) { logs.push(String(m)); } },
    ScriptApp: {},
  };

  const ctx = vm.createContext(sandbox);
  vm.runInContext(gsCode, ctx);

  if (opts.testFinalize) {
    const res = JSON.parse(ctx.doPost({
      postData: {
        contents: JSON.stringify({
          action: "finalize_digest",
          secret: "wh-sec",
          to: "owner@gmail.com",
          subject: "Weekly Digest",
          body_text: "Hello",
          body_html: "<p>Hello</p>",
          digest_sheet_name: "Digests",
          digest_headers: ["Date", "Type"],
          row: ["2026-12-24", "weekly_sunday"],
        }),
      },
    }).getContent());
    return { res, sentEmails, digests: sheets.Digests || [] };
  }

  let error = null;
  try {
    ctx.sendWeeklyDigest();
  } catch (e) {
    error = String(e.message || e);
  }
  return { error, fetchCalls, sentEmails, digests: sheets.Digests || [] };
}

const okResp = {
  ok: true,
  status: "ok",
  local_delivery: true,
  to: "owner@gmail.com",
  subject: "Weekly Digest — 2026-12-24",
  body_text: "Summary text",
  body_html: "<p>Summary html</p>",
  digest_sheet_name: "Digests",
  digest_headers: ["Date", "Type", "Model"],
  digest_row: ["2026-12-24", "weekly_sunday", "gemini/gemini-4-neon"],
};

const results = {
  happy: runScenario({ httpCode: 200, respBody: okResp }),
  http502: runScenario({ httpCode: 502, respBody: { ok: false, error: "LLM timeout" } }),
  mailFailStillArchives: runScenario({ httpCode: 200, respBody: okResp, failMail: true }),
  finalizeIsolation: runScenario({ testFinalize: true, failMail: true }),
};
console.log(JSON.stringify(results));
"""
    res = _run_node_harness(harness)

    # 1. Push-pull happy path
    happy = res["happy"]
    assert happy["error"] is None
    assert len(happy["fetchCalls"]) == 1
    assert happy["fetchCalls"][0]["url"] == "https://health-adaptor.vercel.app/api/digest/weekly"
    assert happy["fetchCalls"][0]["params"]["headers"]["Authorization"] == "Bearer cron-sec"
    sent_payload = json.loads(happy["fetchCalls"][0]["params"]["payload"])
    assert sent_payload["local_delivery"] is True
    assert len(sent_payload["rows"]) == 3  # header + 2 rows
    assert len(happy["sentEmails"]) == 1
    assert happy["sentEmails"][0]["to"] == "owner@gmail.com"
    assert happy["sentEmails"][0]["htmlBody"] == "<p>Summary html</p>"
    assert happy["digests"] == [
        ["Date", "Type", "Model"],
        ["2026-12-24", "weekly_sunday", "gemini/gemini-4-neon"],
    ]

    # 2. Non-200 HTTP throws loudly (does not silently swallow)
    http502 = res["http502"]
    assert http502["error"] is not None
    assert "HTTP 502" in http502["error"]
    assert http502["sentEmails"] == []
    assert http502["digests"] == []

    # 3. Local email failure STILL archives digest_row, then throws clearly
    partial = res["mailFailStillArchives"]
    assert partial["error"] is not None
    assert "Email failed" in partial["error"]
    assert partial["digests"] == [
        ["Date", "Type", "Model"],
        ["2026-12-24", "weekly_sunday", "gemini/gemini-4-neon"],
    ]

    # 4. finalize_digest isolates email error from archive success
    fin = res["finalizeIsolation"]
    assert fin["res"]["ok"] is True
    assert fin["res"]["email_sent"] is False
    assert "Quota exceeded" in fin["res"]["email_error"]
    assert fin["res"]["digest_archived"] is True
    assert fin["digests"] == [["Date", "Type"], ["2026-12-24", "weekly_sunday"]]


def test_apps_script_ensure_headers_expands_columns_past_z():
    from api import sheets

    harness = r"""
const fs = require("fs");
const vm = require("vm");
const gsCode = fs.readFileSync(process.argv[process.argv.length - 1], "utf8");

let maxCols = 26;
let setValuesCalls = 0;
let setNotesCalls = 0;
const inserted = [];
const rows = [["Date", "Custom Col 2"]];
const notes = [[]];

const sheet1 = {
  getLastRow() { return rows.length; },
  getLastColumn() { return rows[0].length; },
  getMaxColumns() { return maxCols; },
  insertColumnsAfter(afterPos, numCols) {
    inserted.push({ afterPos, numCols });
    maxCols += numCols;
  },
  getRange(r, c, nr, nc) {
    if (c + nc - 1 > maxCols) {
      throw new Error(`Range exceeds grid limits. Max columns: ${maxCols}`);
    }
    return {
      getValues() {
        const out = [];
        for (let i = 0; i < nr; i++) {
          const row = rows[r - 1 + i] || [];
          const slice = [];
          for (let j = 0; j < nc; j++) slice.push(row[c - 1 + j] === undefined ? "" : row[c - 1 + j]);
          out.push(slice);
        }
        return out;
      },
      setValues(vals) {
        setValuesCalls++;
        for (let i = 0; i < vals.length; i++) {
          const idx = r - 1 + i;
          if (!rows[idx]) rows[idx] = [];
          for (let j = 0; j < vals[i].length; j++) rows[idx][c - 1 + j] = vals[i][j];
        }
      },
      setNotes(vals) {
        setNotesCalls++;
        for (let i = 0; i < vals.length; i++) {
          const idx = r - 1 + i;
          if (!notes[idx]) notes[idx] = [];
          for (let j = 0; j < vals[i].length; j++) notes[idx][c - 1 + j] = vals[i][j];
        }
      },
    };
  },
  appendRow(r) { rows.push(r); },
  insertRowBefore(idx) { rows.splice(idx - 1, 0, []); },
};

const ss = {
  getSheetByName(n) { return n === "Sheet1" ? sheet1 : null; },
  getSheets() { return [sheet1]; },
};
const sandbox = {
  SpreadsheetApp: { getActiveSpreadsheet: () => ss },
  PropertiesService: { getScriptProperties: () => ({ getProperty: (k) => k === "WEBHOOK_SECRET" ? "sec" : null }) },
  ContentService: {
    MimeType: { JSON: "json" },
    createTextOutput: (t) => ({ _t: t, setMimeType() { return this; }, getContent() { return this._t; } }),
  },
  MailApp: { sendEmail() {} },
  UrlFetchApp: { fetch() {} },
  Logger: { log() {} },
  ScriptApp: {},
};
const ctx = vm.createContext(sandbox);
vm.runInContext(gsCode, ctx);

const headers = """ + json.dumps(sheets.SHEET_HEADERS) + r""";
const headerNotes = """ + json.dumps(sheets.SHEET_HEADER_NOTES) + r""";
const row = headers.map((h, idx) => idx === 0 ? "2026-12-27" : "v" + idx);
const res = JSON.parse(ctx.doPost({
  postData: { contents: JSON.stringify({ action: "append", secret: "sec", sheet_name: "Sheet1", headers, header_notes: headerNotes, row }) },
}).getContent());

const afterFirstSetValues = setValuesCalls;
const afterFirstSetNotes = setNotesCalls;

// Second append with all 29 non-empty custom labels performs 0 setValues and 0 setNotes calls
rows[0][1] = "Still Custom 2";
rows[0][28] = "Custom Max HR";
const res2 = JSON.parse(ctx.doPost({
  postData: { contents: JSON.stringify({ action: "append", secret: "sec", sheet_name: "Sheet1", headers, header_notes: headerNotes, row }) },
}).getContent());

console.log(JSON.stringify({
  res,
  res2,
  maxCols,
  inserted,
  headerRow: rows[0],
  notesRow: notes[0],
  rowCount: rows.length,
  afterFirstSetValues,
  afterFirstSetNotes,
  secondSetValues: setValuesCalls - afterFirstSetValues,
  secondSetNotes: setNotesCalls - afterFirstSetNotes,
}));
"""
    out = _run_node_harness(harness)
    assert out["res"] == {"ok": True}
    assert out["res2"] == {"ok": True}
    assert out["maxCols"] == len(sheets.SHEET_HEADERS)
    assert out["inserted"] == [{"afterPos": 26, "numCols": 3}]
    assert out["headerRow"][:2] == ["Date", "Still Custom 2"]
    assert out["headerRow"][2:28] == sheets.SHEET_HEADERS[2:28]
    assert out["headerRow"][28] == "Custom Max HR"
    assert out["notesRow"][:2] == [None, None]
    assert out["notesRow"][2:] == sheets.SHEET_HEADER_NOTES[2:]
    assert out["afterFirstSetValues"] == 1
    assert out["afterFirstSetNotes"] == 1
    assert out["secondSetValues"] == 0
    assert out["secondSetNotes"] == 0
    assert out["rowCount"] == 3

