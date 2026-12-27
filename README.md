# Daily Reflection Helper (`health-adaptor`)

A lightweight, single-user personal health & reflection web app deployed on **Vercel (FastAPI + Python)** with an optional **zero-OAuth Android Health Connect bridge**.

## Goals

1. **Reduce daily friction** by auto-filling overnight biometrics (Sleep, HRV, and long-term vitals) into a mobile-friendly form styled after the doctor's Google Form.
2. **Submit cleanly to the doctor's Google Form** (`direct_post`, with automatic `prefill_link` fallback if the form requires sign-in).
3. **Archive a richer private history in Google Sheets** (29 columns: the 12 doctor-form fields + submission metadata + 15 long-term biometric columns that stay private to the sheet).
4. **Surface longitudinal trends** with deterministic 7-day vs. 30-day rolling stats, on-demand LLM trend summaries (`gemini-4-neon` by default), and an automated **Sunday 9 PM** email digest archived to a `Digests` tab.

---

## Architecture

```mermaid
flowchart LR
    subgraph Desktop["Desktop / Web (OAuth Mode)"]
        Browser["Browser"]
        HealthAPI["Google Health API v4"]
    end

    subgraph Android["Pixel / Android (Zero-OAuth Bridge Mode)"]
        BridgeApp["android-bridge APK"]
        HC["Health Connect"]
    end

    subgraph Vercel["Vercel Serverless (FastAPI)"]
        App["api/index.py"]
        Insights["api/insights.py"]
    end

    subgraph Targets["External Services"]
        DocForm["Doctor's Google Form"]
        Sheet["Google Sheet (Sheet1 & Digests)"]
        AppsScript["Google Apps Script Web App"]
        LLM["LLM API (Gemini / Anthropic / OpenAI)"]
        Gmail["Gmail (MailApp)"]
    end

    Browser <-->|"Dual OAuth (encrypted cookie)"| App
    App --> HealthAPI
    HC --> BridgeApp
    BridgeApp -->|"HMAC-signed /bridge redirect"| App
    App -->|"POST /formResponse (no redirects)"| DocForm
    App -->|"OAuth Sheets API v4"| Sheet
    App -->|"POST webhook (follow redirects)"| AppsScript
    AppsScript --> Sheet
    AppsScript -->|"Sunday 9 PM trigger"| App
    AppsScript --> Gmail
    App --> Insights --> LLM
```

Two authentication modes share the same UI and stateless Fernet-encrypted `dr_session` cookie (no database or Redis required):

- **Desktop OAuth mode:** Authenticates via Google OAuth 2.0 in two isolated steps (locked to `ALLOWED_EMAIL`).
- **Android Bridge mode (zero-OAuth):** The companion Kotlin app reads Sleep (including Light/Deep/REM/Awake stages), HRV, Heart Rate (min/avg/max), Resting HR, Skin Temp, Respiratory Rate, SpO2, Steps, and Exercises directly from Health Connect on-device (Active Zone Minutes is OAuth-only), signs the payload with HMAC-SHA256 (`BRIDGE_API_KEY`), and opens `/bridge` in a Chrome Custom Tab. Combined with the Google Apps Script webhook, this avoids the 7-day Google Cloud Testing-mode token expiry completely.

---

## Repository Structure

```text
health-adaptor/
├── api/
│   ├── __init__.py
│   ├── index.py          # FastAPI entrypoint, routes, middleware, validation
│   ├── auth.py           # Dual-token Google OAuth, Fernet cookies, CSRF, bridge HMAC
│   ├── health.py         # Google Health API v4 client (Sleep stages, HRV, vitals, HR, AZM, Exercises, Steps)
│   ├── sheets.py         # Google Sheets API v4 + Apps Script webhook helpers
│   ├── forms.py          # Doctor Google Form POST + pre-filled URL builder
│   └── insights.py       # 7d/30d stats engine, multi-provider LLM client, HTML email builder
├── templates/
│   ├── base.html         # Mobile-first sage/olive theme (light + dark mode)
│   ├── index.html        # 12-card reflection form matching the doctor's Google Form
│   ├── success.html      # Confirmation summary & pre-fill fallback button
│   └── insights.html     # 7d vs 30d table, on-demand AI summary & Digests archive toggle
├── scripts/
│   ├── backfill_sheet.py       # Local CLI to add Row 1 notes and backfill blank O:AC biometrics
│   ├── inspect_form.py         # CLI to extract entry.<ID> keys from a Google Form URL
│   └── sheets_apps_script.gs   # Copy-paste Apps Script webhook + Sunday trigger
├── android-bridge/             # Minimal Kotlin Health Connect bridge app (compileSdk 36)
│   ├── build.gradle.kts
│   ├── settings.gradle.kts
│   ├── gradle.properties
│   └── app/
│       ├── build.gradle.kts
│       └── src/main/
│           ├── AndroidManifest.xml
│           ├── java/com/dailyreflection/bridge/
│           │   ├── MainActivity.kt
│           │   └── PermissionsRationaleActivity.kt
│           └── res/
├── tests/                # Pytest unit & route integration suite
├── .github/workflows/
│   └── build-android.yml # Builds app-debug.apk on GitHub Actions (Node 24 actions)
├── .env.example          # Environment variable template
├── .vercelignore         # Keeps android-bridge/, tests/, scripts/, .github/ off Vercel
├── requirements.txt      # Minimal runtime deps for fast serverless cold starts
└── requirements-dev.txt  # Runtime deps + uvicorn + pytest
```

---

## Routes

| Method & Path | Purpose |
| :--- | :--- |
| `GET /` | Loads pre-populated Daily Reflection form (core Sleep + HRV in OAuth mode, or full payload in Bridge mode). |
| `GET /api/biometrics/extra` | Asynchronously fetches the 8 secondary Google Health endpoints with an 8s timeout + retry and explicit failure reporting (or returns cached Bridge extras). |
| `POST /submit` | Validates input (CSRF-protected), submits to Doctor's Form, appends 29-column row (`A:AC`) to Google Sheets. |
| `GET /insights` | Displays deterministic 7-day vs. 30-day averages, bedtime/wake consistency, symptoms, medication changes, and recent workouts. |
| `POST /insights/generate` | Runs the configured LLM over the stats + recent notes; optionally saves to `Digests` tab. |
| `POST /api/digest/weekly` | `Bearer <DIGEST_CRON_SECRET>` endpoint called by Apps Script on Sunday nights; emails digest and archives to `Digests`. |
| `GET /bridge` | Verifies HMAC-signed biometrics from the Android app, sets encrypted session cookie, redirects to `/`. |
| `GET /auth/login` | Starts two-step Google OAuth flow (Health scopes first). |
| `GET /auth/callback` | Handles Health callback → chains to Sheets OAuth → sets `dr_session` cookie. |
| `POST /auth/logout` | Clears `dr_session` cookie. |
| `GET /healthz` | Health check (`{"status": "ok"}`). |

---

## Google Sheet Schema

### Main tab (`SHEET_NAME`, e.g., `Sheet1`) — Columns `A:AC` (29 columns)

Row 1 headers and grid width (expanding past the default 26 columns `Z` → `AC` automatically) are created/upgraded by `ensure_headers()` (and by the Apps Script webhook), which **only adds missing or blank columns** and preserves existing customized Row 1 header text. Hover cell notes describing each column are defined in `SHEET_HEADER_NOTES`.

- **Sent to Doctor's Form & Sheet (`A:L`):**
  `Date` · `To Bed (last night)` · `Out of Bed` · `Sleep Hrs` · `HRV` · `Anxiety` · `Sensitivity` · `Outlook` · `Mental Speed or Decisiveness` · `Symptoms` · `Medication Change Today` · `Notes`
- **Metadata (`M:N`):**
  `Doctor Submitted` · `Submitted At`
- **Private Sheet-only biometrics (`O:AC`):**
  `Resting HR (bpm)` · `Sleep Deep (min)` · `Sleep REM (min)` · `Sleep Awake (min)` · `Sleep Efficiency (%)` · `Skin Temp Delta (°C)` · `Respiratory Rate` · `SpO2 (%)` · `Steps` · `Sleep Light (min)` · `Active Zone Minutes` *(OAuth-only)* · `Exercises` · `HR Min (bpm)` · `HR Avg (bpm)` · `HR Max (bpm)`

*(Note: Fitbit's proprietary **Daily Readiness** and **Sleep Score** are not exposed by either Google Health API v4 or Android Health Connect. Android Health Connect also does not expose Active Zone Minutes.)*

### Archive tab (`DIGEST_SHEET_NAME`, default `Digests`) — Columns `A:F`

`Date` · `Type` (`on_demand` / `weekly_sunday`) · `Model` · `Entries (7d / 30d)` · `Summary` · `Metrics Snapshot JSON`

---

## Environment Variables

Copy `.env.example` to `.env` for local development and mirror the values in **Vercel → Project Settings → Environment Variables**.

| Variable | Required For | Notes |
| :--- | :--- | :--- |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | OAuth mode | Web application OAuth client from Google Cloud Console. |
| `OAUTH_REDIRECT_URI` | OAuth mode | Local: `http://localhost:8000/auth/callback` · Prod: `https://<app>.vercel.app/auth/callback`. |
| `ALLOWED_EMAIL` | All modes | Exact Gmail allowed to sign in (also recipient for the Sunday digest email). |
| `SESSION_SECRET_KEY` | All modes | Fernet key: `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. |
| `SPREADSHEET_ID`, `SHEET_NAME` | Sheets | Target spreadsheet ID and exact **bottom tab name** (e.g., `Sheet1`). |
| `DOCTOR_FORM_ID` | Doctor Form | `<FORM_ID>` from `.../forms/d/e/<FORM_ID>/viewform`. |
| `DOCTOR_FORM_SUBMIT_MODE` | Doctor Form | `direct_post` (default) or `prefill_link`. |
| `DOCTOR_FORM_FIELD_MAP` | Doctor Form | JSON map of internal keys to `entry.<ID>` keys (generated with `scripts/inspect_form.py`). |
| `TIMEZONE` | All modes | IANA timezone (default: `America/Los_Angeles`). |
| `BRIDGE_API_KEY` | Android Bridge | Random hex secret (`secrets.token_hex(32)`), also pasted into the Android app. |
| `SHEETS_WEBHOOK_URL` | Bridge / Digest | Deployed Web app URL from `scripts/sheets_apps_script.gs`. |
| `SHEETS_WEBHOOK_SECRET` | Bridge / Digest | Must match `WEBHOOK_SECRET` in Apps Script Properties. |
| `LLM_PROVIDER` | Insights / Digest | `gemini` (default), `anthropic`, or `openai`. |
| `LLM_MODEL` | Insights / Digest | Defaults to `gemini-4-neon` (Gemini), `claude-sonnet-4-6` (Anthropic), or `gpt-5-mini` (OpenAI). |
| `LLM_API_KEY` | Insights / Digest | API key for the chosen provider. **Use a billing-enabled Gemini key** so health notes aren't used for model training. |
| `DIGEST_CRON_SECRET` | Sunday Digest | Must match `DIGEST_CRON_SECRET` in Apps Script Properties. |
| `DIGEST_SHEET_NAME` | Insights / Digest | Archive tab name (default: `Digests`). |

---

## Local Development & Testing

```bash
# Create virtual environment and install dependencies
uv venv .venv
uv pip install --python .venv/bin/python -r requirements-dev.txt

# Run the full test suite
.venv/bin/python -m pytest -v

# Start local dev server (always open http://localhost:8000, not 127.0.0.1)
.venv/bin/uvicorn api.index:app --reload
```

- **Remember:** `uvicorn --reload` does **not** reload `.env` changes—restart the server after editing `.env`.
- **Inspecting a Google Form:** `.venv/bin/python scripts/inspect_form.py "<GOOGLE_FORM_VIEWFORM_URL>"` prints question titles, types, `entry.<ID>` keys, and `_hour`/`_minute` or `_year`/`_month`/`_day` split hints.

### Backfilling Existing Rows & Row 1 Hover Notes

```bash
# Dry run (default): preview missing Row 1 headers, hover notes, and blank O:AC cells
.venv/bin/python scripts/backfill_sheet.py

# Apply missing Row 1 headers, hover notes, and blank secondary biometric cells
.venv/bin/python scripts/backfill_sheet.py --apply

# Only add missing Row 1 headers and hover notes (skips Google Health API)
.venv/bin/python scripts/backfill_sheet.py --notes-only --apply
```

---

## Deployment & Maintenance Runbooks

### Vercel
- **Do not add a catch-all `vercel.json` rewrite to `/api/index.py`.** Vercel's native zero-config FastAPI detection handles routing automatically; a manual catch-all rewrite causes FastAPI to receive `/api/index.py` as the request path and return `404 {"detail":"Not Found"}`.
- Push changes with Jujutsu (`jj`):
  ```bash
  jj commit -m "Describe change"
  jj bookmark set main -r @-
  jj git push
  ```

### Google Apps Script Webhook & Sunday Digest Trigger
1. Open the Google Sheet → **Extensions → Apps Script** and paste `scripts/sheets_apps_script.gs`.
2. In **Project Settings → Script Properties**, set `WEBHOOK_SECRET`, `APP_BASE_URL`, and `DIGEST_CRON_SECRET`.
3. Click **Deploy → New deployment** (or **Manage deployments → Edit → New version**) as a **Web app** (*Execute as:* **Me**, *Who has access:* **Anyone**).
4. Run `installSundayTrigger` once from the Apps Script editor to schedule the weekly **Sunday 9:00 PM** digest.

### Android Health Connect Bridge APK
- Any push to `main` touching `android-bridge/**` (or manual dispatch) runs `.github/workflows/build-android.yml` and uploads `app-debug.apk` directly as the `daily-reflection-bridge-apk` artifact (unzipped via `archive: false`).
- Download the `.apk` on your Pixel, tap to install, enter `BRIDGE_API_KEY` under **Settings**, tap **Save Settings**, and tap **Grant Health Connect Access** once.

---

## Architecture Notes & Known Gotchas

- **Dual isolated OAuth tokens (required for Google Health API v4):** `health.googleapis.com` rejects any token that also contains the Google Sheets scope (`DISALLOWED_OAUTH_SCOPES`, `"disallowed_scopes": "wise"`). `api/auth.py` requests **Health** scopes and **Sheets** scopes in two separate OAuth steps and intentionally **omits** `include_granted_scopes=true`.
- **Stay in Google Cloud OAuth "Testing" mode:** `googlehealth.*` scopes are Restricted and trigger full verification / CASA audits in Production. For a single-user `@gmail.com` app, Testing mode (with the user added under *Test users*) is the intended setup—only requiring a weekly re-login on desktop OAuth (or never with the Android Bridge).
- **Redirect handling differs by target:**
  - Doctor's Google Form POST uses `follow_redirects=False` so a `302` to Google Sign-In isn't mistaken for an HTTP `200` submission.
  - Google Apps Script Web App POST uses `follow_redirects=True` because Apps Script responds with a `302` to `script.googleusercontent.com`.
- **Google Health Protobuf JSON:** `summary.minutesAsleep` and `steps.countSum` may be serialized as strings (e.g., `"455"`). Always coerce via `float()` / `int()`.
- **Fernet cookie quoting:** Python's `SimpleCookie` wraps values containing `=` (Fernet base64 padding) in double quotes; `auth.decrypt_session()` strips optional surrounding quotes.
- **Refreshed token persistence in FastAPI:** Setting cookies on a dependency-injected `Response` is ignored when returning `TemplateResponse`. `get_valid_session()` stores updated tokens on `request.state.refreshed_session`, which an HTTP middleware writes back onto the outgoing response.
- **Python 3.9 compatibility:** FastAPI endpoint query/form annotations in `api/index.py` use `Optional[str]` / `List[str]` (not `str | None`) so the app runs cleanly on macOS system Python 3.9 as well as newer runtimes.
- **Android Gradle requirements:** `androidx.health.connect:connect-client:1.1.0` requires **AGP 8.9.1+**, **Gradle 8.11.1+**, and **`compileSdk = 36`** (`minSdk = 28` / `targetSdk = 35` remain compatible).
