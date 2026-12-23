# Tax Document Hub

A local-first desktop app for collecting, reading, and verifying US tax documents.
Every AI step runs on your own machine through **LM Studio**, **Ollama**,
**llama.cpp**, **vLLM**, **Jan**, or any OpenAI-compatible server bound to
`localhost` / `127.0.0.1`. No document, figure, or filename is ever sent to a
remote service.

**All five milestones are implemented.**

---

## What it does today

**Documents (M1)**

1. You describe your tax situation once — employers, brokerages, properties, HSA.
2. That builds a checklist of the documents to expect this year.
3. You drop PDFs or scans in. Each one is classified, read, and filed into the right folder.
4. You review every extracted figure side by side with the source document and confirm it.
5. A readiness meter tracks how much of the year is verified.

**Rental expenses (M2)**

6. You import bank and credit card CSVs. Columns are detected automatically; you
   confirm the mapping before anything is saved.
7. Each transaction is sorted into a Schedule E bucket — by your own rules first,
   then by similarity to what you have already confirmed, then by the model.
8. You review in a keyboard-driven queue. Correcting a category offers to become
   a standing rule.
9. Receipts are read and matched to transactions by amount and date.
10. A Schedule E summary shows per-line totals, with capital improvements held
    separately from deductible expenses.

**Crypto (M3)**

11. You import exports from Coinbase, Kraken, Gemini, Crypto.com, Robinhood, or
    any wallet. The format is detected from the headers.
12. Transfers between your own accounts are paired automatically, so moving coins
    is not mistaken for selling them.
13. Cost basis is computed lot by lot — FIFO by default, or specific
    identification if you want it.
14. Form 8949 short and long term CSVs come out the other end, plus a Schedule 1
    file for staking, mining, and airdrop income.

**Cross-checks (M4)**

15. Run the checks and the app looks across everything: documents you expected
    but never added, figures that swung hard against last year, mortgage interest
    counted twice, unpaired crypto transfers, repairs large enough to be
    improvements.
16. Findings land in an Issues view split into things that would block filing and
    things merely worth a look. You can set any of them aside with a reason.
17. A readiness gate tells you whether the year is actually done.

**The package (M5)**

18. When the checks clear, generate the package: a summary packet in TurboTax's
    own interview order, a tickable line-by-line transcription checklist, a
    Schedule E PDF per property, a capital improvements log, importable CSVs, and
    a zip of every source document.

**Multi-Country Tax Rules & Monthly Forecast**

19. **Pluggable jurisdiction rules (`python/tax_rules/`)**: Phase 1 ships with **USA** (`US`, Jan–Dec USD, federal brackets + LTCG stacking + Form 8959/8960 + optional effective state tax rate % + IRS Safe Harbor & Q1–Q4 1040-ES) and **India** (`IN`, Apr–Mar INR, side-by-side New Regime Sec. 115BAC vs. Old Regime 80C/80D/HRA, STCG Sec. 111A / LTCG Sec. 112A, 4% cess, and Sec. 234B/234C Advance Tax installments), plus India checklists (`in_form16`, `in_capital_gains`, `in_ais_26as`, `in_itr`).
20. **Monthly YTD Statements & Forecast (`Forecast` tab)**: Track monthly paystubs (`paystub`) and brokerage statements (`monthly_brokerage_statement`), or upload a mid-year **Robinhood / broker Activity CSV** to compute FIFO realized ST/LT P&L, dividends, and interest into monthly YTD snapshots alongside quarterly estimated / advance tax payments and a next-year tax outlook.

**MCP Integrations & Curated Marketplace**

21. **Extensible Local MCP Connectors (`Settings` & `Forecast`)**: Connect local `stdio` commands or loopback HTTP/SSE MCP servers (`127.0.0.1` enforced by default; remote endpoints blocked unless HTTPS + explicit opt-in consent). Secrets live exclusively in your OS Keychain (`keyring`), never in `app.db`.
22. **Preview-Before-Import YTD Contract & Starter Server**: Supports read-only `fetch_ytd_pnl`, `fetch_dividends_interest`, and `fetch_statements` tools (including [scripts/mcp_broker_template.py](scripts/mcp_broker_template.py) for local Robinhood/broker CSVs or `--demo` mode) and a curated catalog featuring local Filesystem/SQLite MCPs and Marketplace plugins (`gdrive`, `gmail`, `gsheets`, `zohobooks-antigravity`, `stripe`, `dropbox`, `notion`). Nothing writes to SQLite until you explicitly confirm the preview.

Nothing counts toward your return until you confirm it. The app never marks a
document or a transaction verified on its own.

---

## Principles

| | |
|---|---|
| **Local-only** | No cloud storage, no remote inference, no telemetry. |
| **You are the backstop** | AI extracts; you verify. Confirmation is always an explicit action. |
| **Determinism over cleverness** | Anything affecting tax outcomes runs on plain code, never on model output. |
| **No e-filing** | The app prepares a package. Filing happens in TurboTax or with a preparer. |

---

## Requirements

- **Node.js 20+**
- **Python 3.11+**
- **An LLM provider** — configure anytime in the **Settings** tab:
  - **Local open-model servers (default, 100% on-device):**
    - **[LM Studio](https://lmstudio.ai)** (`http://127.0.0.1:1234/v1`) — start the Local Server, load an open instruct/vision model (e.g. Qwen2.5 / Qwen2.5-VL / Gemma 3), click **Test & fetch models**, and save. Leave classification/vision blank to reuse your single loaded model.
    - **[Ollama](https://ollama.com)** (`http://127.0.0.1:11434`, default) with the models below pulled.
    - **llama.cpp** (`:8080/v1`), **vLLM** (`:8000/v1`), **Jan** (`:1337/v1`), or any custom OpenAI-compatible server on `127.0.0.1` / `localhost` / `[::1]` (non-loopback hosts are strictly blocked).
  - **Opt-in Cloud APIs & Hybrid Mode:**
    - **Google Gemini** (`google-genai` SDK with `store=False`, no server-side retention) and **Anthropic Claude** (`Messages API`).
    - API keys live exclusively in your **OS Keychain** (`keyring` — Windows Credential Manager / macOS Keychain / Linux Secret Service) or environment variables (`GEMINI_API_KEY`, `ANTHROPIC_API_KEY`) — never stored in plain text in `app.db`.
    - Includes an automatic **pre-send PII redaction shield** (SSNs, IRS IP PINs, bank routing/account numbers, plus optional custom terms) and **Hybrid Mode** to keep scanned page OCR & semantic embeddings 100% local while using Gemini/Claude only for redacted text extraction.

```bash
ollama pull qwen2.5:7b-instruct-q4_K_M   # field extraction   (~4.5GB VRAM)
ollama pull llama3.2:3b                  # classification     (~2GB VRAM)
ollama pull qwen2-vl:7b                  # scanned documents  (~6GB VRAM)
ollama pull nomic-embed-text             # optional: search   (~275MB)
```

Target hardware is an NVIDIA GPU with 8GB+ VRAM on Windows 10/11 or Ubuntu 22.04+.
Models load and unload on demand, so they do not all need to fit at once.

`nomic-embed-text` is optional. Without it the app runs normally; you lose search
by meaning and duplicate detection.

---

## Setup

### One-command local install & test

**Windows (PowerShell):**

```powershell
# Inside an existing clone (installs missing Git/Node 20+/Python 3.12 via winget,
# creates .venv, installs Python + Node deps, enables privacy hooks, runs tests):
powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1 -AutoInstall

# Launch configured for LM Studio (127.0.0.1:1234/v1):
.\scripts\start.ps1 -LMStudio

# Or run tests only:
.\scripts\start.ps1 -TestOnly
```

On a brand-new Windows machine with no clone yet, download `scripts/setup.ps1`
and run it with `-TargetDir C:\dev\tax-hub -AutoInstall -Start -LMStudio` to
clone from GitHub, install prerequisites, run the test suite, and start the app.

**macOS / Linux / WSL:**

```bash
chmod +x scripts/setup.sh scripts/start.sh
./scripts/setup.sh
./scripts/start.sh --lmstudio      # or ./scripts/start.sh --test
```

### Manual setup

```bash
npm install                     # also installs the renderer
pip install -r python/requirements.txt

npm run dev                     # Vite + Electron with hot reload
```

The Electron main process automatically uses `.venv` if present (otherwise
`TAXHUB_PYTHON` or system Python), starts the Python sidecar on a free port
beginning at 8756, and waits for `/health` before opening a window.

Optional environment variables: `TAXHUB_PYTHON` (override Python executable),
`TAXHUB_PORT` (default `8756`), `TAXHUB_DATA_ROOT` (default `~/Documents/TaxHub`),
and `TAXHUB_LLM_PRESET` / `TAXHUB_LLM_PROVIDER` / `TAXHUB_LLM_BASE_URL` /
`TAXHUB_LLM_EXTRACT_MODEL` / `TAXHUB_LLM_CLASSIFY_MODEL` /
`TAXHUB_LLM_VISION_MODEL` / `TAXHUB_LLM_EMBED_MODEL` (initial local model defaults
before saving via the UI).

### Enable local privacy Git hooks

```bash
git config core.hooksPath .githooks
```

This runs `scripts/privacy_check.py` automatically on every `git commit` and
`git push` so real tax documents, financial CSVs, SSNs/EINs, or secrets cannot
leave your machine.

### Packaging & Installers (Windows & macOS)

Tax Document Hub builds self-contained desktop installers with a bundled
PyInstaller backend (`taxhub-sidecar`), React UI, and Electron shell — **no
Python or pip installation is required on the end user's machine**:

- **Windows (`x64`):** `Tax-Document-Hub-<version>-Windows-x64-Setup.exe` (NSIS installer with desktop & Start Menu shortcuts)
- **macOS (`arm64` Apple Silicon & optional `x64` Intel):** `Tax-Document-Hub-<version>-macOS-<arch>.dmg` and `.zip`

**Build via GitHub Actions (`.github/workflows/release.yml`):**

1. **Manual build (downloadable artifacts):** Open **Actions → Package Desktop Installers → Run workflow**.
2. **Tag a GitHub Release:**
   ```bash
   git tag v1.0.0
   git push origin v1.0.0
   ```
   When all jobs pass, installers and `SHA256SUMS-*.txt` checksums are attached automatically to the GitHub Release.

> **Note on code signing:** Builds succeed unsigned by default. To enable Windows/macOS signing and notarization, add optional repository secrets: `CSC_LINK`, `CSC_KEY_PASSWORD`, `APPLE_ID`, `APPLE_APP_SPECIFIC_PASSWORD`, and `APPLE_TEAM_ID`. On unsigned macOS builds, right-click the app → **Open** (or clear quarantine via System Settings → Privacy & Security) on first launch.

### Running the backend on its own

```bash
cd python
python server.py --port 8756 --data-root ~/Documents/TaxHub
curl localhost:8756/health
```

### Keyboard review

The expense review queue is built for speed:

| Key | |
|---|---|
| `j` / `k` | Move down / up |
| `1`–`9` | Assign repairs, cleaning, utilities, supplies, insurance, management, taxes, capital improvement, personal |
| `x` | Select for a bulk action |

### Tests

```bash
npm run test:python             # 213 tests, no local model server required
python scripts/privacy_check.py --mode repo
```

The suite stubs the model layer, so hashing, validation, file placement,
checklist linking, embedding degradation, and the privacy scanner are all
exercised offline.

### Test fixtures

```bash
python scripts/make_fixtures.py
```

Writes synthetic W-2, 1098, 1099-B, 1099-DIV, and 5498-SA PDFs to
`fixtures/synthetic/` (uses `reportlab`, already included in
`python/requirements.txt`), including one deliberately inconsistent W-2 that
the validators should flag. Every figure is invented — `fixtures/synthetic/` is
the only path where `.gitignore` and the privacy guardrail allow `.pdf` and
`.csv` files through.

`fixtures/synthetic/` also holds two expense CSVs — a Chase-style card export
with signed amounts and a bank export with separate debit and credit columns —
covering repairs, utilities, a capital improvement, and a personal charge that
should be excluded.

Five crypto exports are there too: a Coinbase history with a prior-year buy, a
crypto-to-crypto convert, staking income, and a wallet send; a matching wallet
import for that send; a Kraken ledger with its asset aliases and missing USD
values; a Crypto.com App export; and a Robinhood activity export that pairs an
incoming ETH transfer with the Crypto.com withdrawal.

---

## Architecture

```
Electron main  ──spawns──▶  Python sidecar (FastAPI, 127.0.0.1)
     │                            │
     │                            ├── SQLite  (app.db)
   React UI  ──HTTP──────────────▶├── Local LLM (LM Studio :1234 / Ollama :11434 / llama.cpp)
   (Vite +                        └── filesystem (Documents/TaxHub)
    Tailwind)
```

| Path | What lives there |
|---|---|
| `electron/` | Main process, preload bridge, sidecar lifecycle |
| `renderer/` | React UI — Setup, Dashboard, DocumentReview, RentalExpenses, ScheduleESummary, Crypto, Carryforwards, Issues, Package, Settings |
| `python/server.py` | FastAPI routes, per-launch session token guard, and lock middleware |
| `python/security/` | `scrypt` passphrase lock, idle auto-lock, OS Keychain quick-unlock, and AES-256-GCM encrypted file vault |
| `python/llm/` | Pluggable LLM backends (LM Studio, Ollama, llama.cpp, vLLM, Jan + opt-in Google Gemini & Anthropic Claude), OS keyring secrets, PII redaction, and hybrid routing |
| `python/pipeline.py` | Document ingestion: hash → read → classify → extract → validate → file → embed |
| `python/carryforwards.py` | Deterministic multi-year loss carryforwards & MACRS rental depreciation schedules |
| `python/extractors/` | PDF text, vision fallback, Ollama extraction, validators |
| `python/embeddings/` | sqlite-vec semantic search, duplicate detection, similarity assist |
| `python/csv_import.py` | Bank/card CSV parsing, column detection, vendor cleaning, dedupe keys |
| `python/expenses.py` | Three-tier categorization, verification, Schedule E totals |
| `python/rules.py` | Standing rules learned from your corrections |
| `python/receipts.py` | Receipt OCR and amount/date matching |
| `python/classifiers/` | Batch Schedule E classification with confidence thresholds |
| `python/crypto/parsers.py` | Coinbase, Kraken, Gemini, Crypto.com, Robinhood, Etherscan, and generic export parsers |
| `python/crypto/ledger.py` | Crypto import, transfer matching, manual reclassification |
| `python/crypto/basis.py` | Lot tracking and FIFO / specific-ID cost basis. No model involved |
| `python/crypto/form8949.py` | Form 8949 and Schedule 1 CSV generation |
| `python/issues/snapshot.py` | Frozen year snapshots for year-over-year comparison |
| `python/issues/evaluators.py` | Every check, as a registry of pure functions |
| `python/issues/engine.py` | Issue persistence, dismissal survival, readiness gate |
| `python/output/collect.py` | Gathers verified figures into TurboTax interview order |
| `python/output/render.py` | PDF rendering for all four documents |
| `python/output/package.py` | Package assembly, CSVs, source bundle, manifest |
| `python/models/` | Pydantic schema per form type; Schedule E category definitions |
| `python/db/` | Numbered migrations, repository |
| `scripts/` | Local bootstrap & launchers (`setup.ps1`, `start.ps1`, `setup.sh`, `start.sh`), fixture generator (`make_fixtures.py`), and privacy scanner (`privacy_check.py`) |
| `.githooks/` | Local `pre-commit` and `pre-push` privacy guardrails |
| `.github/workflows/` | GitHub Actions PR privacy guardrail and CI test/build workflows |

### Where your data lives

```
~/Documents/TaxHub/
├── app.db
└── years/2025/
    ├── 00_Tax_Returns/     01_Income/          02_Primary_Home/
    ├── 03_Rental/          04_HSA/             05_Other/
    └── 99_Generated/
```

Outside the repo, in a folder you can open and browse. Original files are moved
here under canonical names, never copied into an opaque app directory.

---

## The extraction pipeline

1. **Hash** — SHA256; an identical file is never ingested twice.
2. **Read** — `pdfplumber` for the text layer (with optional in-memory unlock for
   password-protected PDFs — passwords are never logged or persisted). Under 50
   characters means it's a scan, so pages render at 200dpi and go to the vision
   model instead.
3. **Classify** — local model picks one of 23 known form types (including
   `tax_return_federal`, `tax_return_state`, `irs_transcript`, `1099-R`,
   `1099-DA`, `charitable_receipt`, `vehicle_purchase`,
   `foreign_account_statement`, expanded `W-2` Box 12, and expanded `K-1`), or
   `unknown`.
4. **Route** — the form type selects a Pydantic schema.
5. **Extract** — Qwen2.5 fills that schema in JSON mode, with one stricter retry.
6. **Validate** — deterministic checks only: Box 4 against 6.2% of Box 3,
   qualified dividends against total, EIN format, year-over-year swings past 40%.
7. **File** — moved into the category folder under a canonical name.
8. **Match** — linked to the checklist row whose expected issuer matches.
9. **Persist** — saved as `extracted`, awaiting your review.
10. **Embed** *(optional)* — vector written, then a near-duplicate check that
    catches a re-scanned copy the hash comparison would miss.

Every step degrades rather than fails. An unreadable file still produces a
record you can correct by hand.

---

## How expenses get categorized

Three tiers run in order, cheapest and most certain first:

1. **Your rules.** Exact string matches you have accepted. Free, deterministic,
   and final — a rule always beats the model.
2. **Similarity** *(optional)*. Nearest verified neighbours via sqlite-vec. Needs
   five neighbours with at least three agreeing before it will suggest anything,
   and its result is always a suggestion you still have to confirm.
3. **The model.** Llama 3.2 in batches of 20. Confidence at or above 0.85 clears
   the review flag; between 0.50 and 0.85 the category is applied but still
   flagged; below 0.50 it becomes `unclear_needs_review`.

`depreciation` is never assigned automatically from bank CSV rows — track
depreciable buildings, capital improvements, and appliances on the Schedule E
Depreciation tab (straight-line MACRS 27.5-yr U.S. residential, 30-yr ADS
foreign residential, 5-yr / 15-yr personal property) with year-over-year rollover.
When you correct a category, the app offers to turn that correction into a rule
and tells you how many existing transactions it would affect. It never creates
the rule on its own.

**Repairs versus capital improvements** is the distinction that matters most: a
repair restores original condition and deducts this year; an improvement betters
or adapts the property and gets depreciated instead. Improvements are tracked in
their own view and kept out of the Schedule E deduction total.

---

## How crypto gains are computed

Nothing in this path touches a model. Tax outcomes have to be reproducible, so
lot tracking is plain deterministic code and the whole year rebuilds from scratch
on every recompute — the result never depends on the order you happened to import
files in.

**What creates a lot:** a buy, income at its fair market value on receipt, the
receive side of a trade, and an unmatched transfer in.

**What consumes lots:** a sale, spending crypto, and the give side of a trade.

**What does nothing at all:** matched transfers between your own accounts, and
fiat deposits or withdrawals.

**Transfer matching** is the piece that prevents the most expensive kind of
error. Moving coins between your own wallets is not a sale, but the sending
exchange reports a withdrawal and the receiver reports a deposit. Left unpaired,
those look like a disposal and a fresh purchase — inventing a taxable gain that
never happened. Pairs are matched on the same asset, quantities within 2% (gas
shaves a little off in transit), and a 72-hour window. Anything unpaired is
surfaced for you to resolve rather than quietly assumed either way.

**A trade is two events.** Swapping 4 ETH for 80 SOL disposes of the ETH at fair
market value and opens a SOL lot at that same value. Selling the SOL later draws
on that basis.

**Staking, mining, and airdrops are ordinary income** at the moment you receive
them, and that value becomes the basis for when you eventually sell. They go on
Schedule 1, not Form 8949.

**Holding period** uses the calendar anniversary rather than a 365-day count, so
a leap year does not silently turn a same-date sale into a long-term gain.

When a USD value is missing from a source file — Kraken ledgers omit them
entirely — the app flags the transaction and asks you rather than fetching a
price. A guessed price is a wrong tax return.

---

## What the checks look for

Every evaluator is a pure function of the database plus last year's snapshot. No
model decides what appears in the Issues list, which is why each finding can
state exactly what triggered it.

**Blockers** — filing on this would likely be wrong:
- A document your profile expects that was never added
- A document read but never confirmed by you
- Fewer 1098s on file than you have mortgaged properties
- Mortgage interest claimed both from a 1098 and as bank transactions
- Rental transactions with a suggested category but no confirmation
- Crypto transactions with no USD value, or transfers with no counterpart
- Crypto sales recorded but cost basis never rebuilt

**Worth a look** — probably fine, but check:
- A figure up or down more than 30% against last year, above a $500 floor
- A document type you filed last year and not this year
- Two documents of the same type from the same issuer
- Excess Social Security tax withheld across multiple W-2s (Schedule 3 Line 11 credit) or over-withheld by a single employer
- Additional Medicare Tax (Form 8959) and Net Investment Income Tax (Form 8960) threshold alerts by filing status
- Cash-basis payment dates outside the tax year on property tax, charitable, and vehicle purchase receipts
- Form 1099-R Box 7 Code `P` (prior-year taxable excess contribution) and Code `1` (early distribution / Form 5329) alerts
- Combined W-2 Box 12 Code `W` and Form 5498-SA HSA limit & reconciliation checks
- A rental with no insurance or property tax recorded
- A repair of $2,500 or more that might be a capital improvement
- Crypto sold with no cost basis behind it

**Two calibration decisions worth knowing:** a big percentage swing on a trivial
amount is ignored, because $20 to $60 of interest is not news. And when both
years name an issuer and the names disagree, they are not compared at all —
changing jobs is not an anomaly, and reporting it as one teaches people to ignore
the whole list.

Re-running is idempotent: a finding that fires again updates its existing row, a
finding that stops firing is auto-resolved, and a dismissal survives every future
run. Snapshots freeze a completed year so that editing an old document does not
silently change what last year "said" during a comparison.

---

## The package

The last step turns everything above into material you carry into TurboTax.
Each run writes its own timestamped folder under `99_Generated/`; an earlier
package is a record of what you exported and is never overwritten.

**Human-readable**

- `Tax_Prep_Summary_<year>.pdf` — every confirmed figure, in TurboTax's own
  interview order, ending with anything still outstanding
- `Transcription_Checklist_<year>.pdf` — one tickable line per figure, grouped by
  the TurboTax screen it belongs on
- `Rental_Schedule_E_<property>_<year>.pdf` — per-line totals, the capital
  improvements held out of them, and every confirmed transaction
- `Capital_Improvements_<year>.pdf` — the log to carry into your depreciation
  schedule

**Machine-readable**

- `form_8949_short_term_<year>.csv` and `form_8949_long_term_<year>.csv`
- `schedule_1_crypto_income_<year>.csv`
- `schedule_e_<property>_<year>.csv` — one row per transaction with its IRS line
  number
- `source_documents_<year>.zip` — every original document, receipt, and imported
  CSV, organized by category
- `MANIFEST.json` and `README.txt`

**The gate.** Generating with open blockers is refused by default. You can
override it, and if you do, the packet says so on its first page, lists the
outstanding items at the end, and the manifest records that it was exported
anyway. Nothing unconfirmed is ever estimated — it is simply left out, which is
why the summary and your bank statements can differ and still both be right.

---

## API

| Method | Path | |
|---|---|---|
| GET | `/health` | Active local LLM reachability, missing models, embedding status, schema version |
| GET/PUT | `/settings/llm` | View or save LLM connector settings (local servers + opt-in Google Gemini / Anthropic Claude, hybrid routing, PII redaction) |
| POST | `/settings/llm/test` | Probe a candidate provider/URL/key and discover available models without saving |
| DELETE | `/settings/llm/api-key/{provider}` | Remove a stored cloud API key from the OS keychain |
| GET | `/auth/status` | App lock state, idle auto-lock timeout, and AES-256-GCM vault status |
| POST | `/auth/setup` | Enable passphrase lock and optionally encrypt existing documents/receipts at rest |
| POST | `/auth/unlock` | Unlock the app with passphrase (or OS Keychain quick-unlock) |
| POST | `/auth/lock` | Lock immediately and clear the in-memory vault decryption key |
| PUT | `/auth/settings` | Rotate passphrase/rekey vault, toggle AES-256-GCM encryption, or disable lock |
| GET | `/doc-types` | Supported document types |
| GET | `/years` | Configured tax years and default active year |
| GET/PUT | `/years/{year}/profile` | Tax profile; saving regenerates the checklist |
| GET | `/years/{year}/checklist` | Checklist items and readiness metrics |
| GET | `/years/{year}/dashboard` | Checklist by category, readiness, documents needing review, issue counts |
| GET | `/years/{year}/documents` | List ingested documents for a year |
| POST | `/years/{year}/documents` | Upload and run the pipeline |
| GET | `/years/{year}/documents/search?q=` | Semantic search, falling back to text match |
| GET | `/documents/{id}` | Document with extracted fields |
| GET | `/documents/{id}/file` | Download/view the original filed document |
| PUT | `/documents/{id}/fields` | Save your corrections and mark verified |
| POST | `/documents/{id}/reextract` | Re-run extraction, e.g. after a model upgrade |
| DELETE | `/documents/{id}` | Move to trash and unlink from the checklist |
| POST | `/embeddings/reindex` | Rebuild vectors for a year or everything |
| GET | `/embeddings/reindex/{job_id}` | Poll status of a reindex job |

### Rental expenses

| Method | Path | |
|---|---|---|
| GET | `/categories` | The 18 Schedule E buckets with IRS line numbers |
| GET | `/years/{year}/properties` | Rental properties from the profile |
| POST | `/years/{year}/expenses/preview` | Parse a CSV without saving; returns the detected mapping |
| POST | `/years/{year}/expenses/import` | Import, skipping duplicates and income rows |
| POST | `/years/{year}/expenses/categorize` | Run the three-tier categorization |
| GET | `/years/{year}/transactions` | Filter by property, category, review state, or text |
| POST | `/years/{year}/transactions` | Add a manual transaction (cash, mileage) |
| GET | `/transactions/{id}` | Fetch a single expense transaction |
| PUT | `/transactions/{id}/verify` | Confirm a category; may return a rule suggestion |
| PUT | `/transactions/verify-bulk` | Confirm many at once |
| GET | `/transactions/{id}/similar` | Neighbours behind a similarity suggestion |
| GET/POST | `/years/{year}/rules` | List or create standing rules |
| DELETE | `/rules/{id}` | Delete a standing rule |
| GET/POST | `/years/{year}/receipts` | List receipts or upload and read a receipt |
| GET | `/receipts/{id}/matches` | Transactions matching on amount and date |
| PUT | `/receipts/{id}/link` | Attach a receipt to a transaction |
| GET | `/receipts/{id}/file` | Download/view a stored receipt file |
| DELETE | `/receipts/{id}` | Delete a receipt |
| GET | `/years/{year}/schedule-e` | Per-line totals and completeness |
| GET | `/years/{year}/capital-improvements` | The depreciation-schedule log |

### Crypto

| Method | Path | |
|---|---|---|
| GET/POST | `/years/{year}/crypto/accounts` | Exchanges and wallets |
| POST | `/years/{year}/crypto/preview` | Detect the format and summarize without saving |
| POST | `/years/{year}/crypto/import` | Import, dedupe, and auto-match transfers |
| GET | `/years/{year}/crypto/transactions` | Filter by kind, asset, review state, missing price |
| PUT | `/crypto/transactions/{id}` | Reclassify or supply a missing USD value |
| PUT | `/crypto/transactions/{id}/verify` | Mark a crypto transaction verified |
| PUT | `/crypto/transactions/verify-bulk` | Verify multiple crypto transactions at once |
| POST | `/years/{year}/crypto/match-transfers` | Re-run automatic transfer pairing |
| GET | `/years/{year}/crypto/unmatched-transfers` | Transfers with no counterpart |
| POST | `/crypto/transfers/link` | Pair two transfers by hand |
| DELETE | `/crypto/transfers/{id}/link` | Unlink a paired transfer |
| POST | `/years/{year}/crypto/recompute?method=` | Rebuild all lots and disposals |
| GET | `/years/{year}/crypto/summary` | Short/long term totals, income, holdings |
| GET | `/years/{year}/crypto/disposals` | Every taxable disposition |
| GET | `/crypto/disposals/{id}` | Which lots a disposal consumed |
| GET | `/years/{year}/crypto/form-8949/preview` | Preview Form 8949 & Schedule 1 rows without writing files |
| POST | `/years/{year}/crypto/form-8949` | Write Form 8949 & Schedule 1 export CSVs |

### Cross-checks

| Method | Path | |
|---|---|---|
| POST | `/years/{year}/issues/evaluate` | Run every check and reconcile with stored issues |
| GET | `/years/{year}/issues` | Filter by status, severity, or area |
| GET | `/years/{year}/readiness` | The gate: blockers outstanding, documents confirmed |
| PUT | `/issues/{id}/dismiss` | Set aside with a reason; survives future runs |
| PUT | `/issues/{id}/reopen` | Bring a dismissed issue back |
| GET | `/entities/{type}/{id}/issues` | Issues attached to one document or transaction |
| POST | `/years/{year}/snapshot` | Freeze the year for next year's comparisons |
| GET | `/snapshots` | List frozen year snapshots |

### The package

| Method | Path | |
|---|---|---|
| GET | `/years/{year}/package/preview` | What would be written, without writing it |
| POST | `/years/{year}/package?export_anyway=` | Build it; refused while blockers are open |
| GET | `/years/{year}/packages` | Every package generated, with its manifest |
| GET | `/packages/{id}/files/{name}` | Download one file from a package |

### Carryforwards & Depreciation

| Method | Path | |
|---|---|---|
| GET/POST | `/years/{year}/carryforwards` | List or upsert Form 8582 / 8995 / Schedule D / charitable carryforwards |
| DELETE | `/carryforwards/{id}` | Delete a carryforward entry |
| POST | `/years/{year}/carryforwards/rollover` | Idempotently roll positive balances forward from `year - 1` |
| GET/POST | `/years/{year}/depreciation` | List or add depreciable rental assets (MACRS straight-line Line 18) |
| DELETE | `/depreciation/{id}` | Delete a depreciation asset |
| POST | `/years/{year}/depreciation/rollover` | Roll active assets with remaining basis forward from `year - 1` |

---

## Roadmap

| # | Delivers | Status |
|---|---|---|
| 1 | Profile, checklist, ingest, extraction, verification, dashboard | **Built** |
| 2 | Rental expense CSVs, Schedule E categorization, receipts, rules engine | **Built** |
| 3 | Crypto CSVs, transfer matching, FIFO cost basis, Form 8949 | **Built** |
| 4 | Year-over-year deltas, missing-document detection, Issues view | **Built** |
| 5 | Tax Prep Summary PDF, transcription checklist, source bundle | **Built** |

Each milestone bumps `schema_version` by one and ships an idempotent migration in
`python/db/migrations/`, applied in numbered order on startup. Every upgrade step
has a test asserting that data from the prior version survives it.

---

## A note on privacy

The repo contains only application code, tests, CI workflows, and invented
synthetic fixtures (`fixtures/synthetic/`). Keep all real tax documents and
local databases outside the repo (default `~/Documents/TaxHub`).

Three automated layers guard against accidental data leaks:

1. **`.gitignore`** blocks databases (`*.db`, `*.sqlite*`), `years/`,
   `local-data/`, `private/`, `.env*`, tax software files (`*.tax*`), images,
   spreadsheets, and every `.pdf` / `.csv` outside `fixtures/synthetic/`.
2. **Local Git hooks (`.githooks/pre-commit` & `.githooks/pre-push`)** run
   `scripts/privacy_check.py` before commits and pushes to block forbidden file
   types, SSNs, unapproved EINs, IRS IP PINs, bank routing/account numbers, and
   secrets. You can optionally place personal blocklist terms in the untracked
   local file `.git/local-privacy-blocklist.txt` (never committed) for an extra
   local check.
3. **GitHub Actions PR Guardrail (`.github/workflows/privacy-guard.yml`)** runs
   the same scanner across the full tracked tree, pull request diffs, and commit
   messages on every pull request and push to `main`.

At runtime the app makes no outbound network calls beyond `127.0.0.1`.
