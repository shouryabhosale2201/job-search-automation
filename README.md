# job-tailor-bot

Daily GitHub Actions pipeline (runs at **7:30 AM IST / `0 2 * * *` UTC**) that discovers fresh 0–3 YOE software engineering jobs across **Greenhouse**, **Lever**, and **Ashby**, tailors an isolated 1-by-1 resume per JD strictly from your verified experience bank, renders deterministic ATS-safe single-page A4 `.docx` resumes, and publishes a daily Markdown digest (+ optional Telegram/Slack notification).

## Project Structure

```text
job-tailor-bot/
├── .github/workflows/daily_jobs.yml   # Daily 7:30 AM IST schedule + artifact upload + state commit
├── config/companies.yaml              # 89 live-verified India/Remote companies (Greenhouse, Lever, Ashby, Workday, SmartRecruiters, Workable)
├── data/experience_bank.example.md    # Public template (copy to gitignored data/experience_bank.md)
├── state/seen_jobs.json               # Persistent deduplication ledger
├── src/
│   ├── models.py                      # Pydantic schemas for ATS postings & structured LLM output
│   ├── discover_ats.py                # Optional web-wide Greenhouse/Lever/Ashby board discovery (Serper)
│   ├── fetch_jobs.py                  # Concurrent ATS + global feed fetcher (Himalayas/Jobicy/Remotive/RemoteOK)
│   ├── semantic_ranker.py             # Hybrid semantic JD ranker (Gemini embeddings + TF-IDF fallback)
│   ├── tailor.py                      # 1-by-1 isolated Gemini/Anthropic structured tailoring + audit retry
│   ├── verify.py                      # Deterministic zero-fabrication audit gate (tools + metrics)
│   ├── render_docx.py                 # Deterministic A4 Georgia DOCX renderer with auto single-page fitter
│   ├── pdf_export.py                  # LibreOffice headless PDF converter & verified 1-page gate
│   ├── notify.py                      # Optional Telegram Bot & Slack Webhook notifications
│   └── main.py                        # Pipeline orchestrator & digest.md writer
└── output/YYYY-MM-DD/                 # Generated .docx files + digest.md (gitignored; uploaded as artifact)
```

## Quick Start (Local)

1. **Create your private experience bank** (gitignored so personal phone/email never enter git):
   ```bash
   cp data/experience_bank.example.md data/experience_bank.md
   # Edit data/experience_bank.md with your verified career facts, links, and projects
   ```
2. **Create a virtual environment & install dependencies:**
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```
3. **Configure environment variables:**
   ```bash
   cp .env.example .env
   # Add GEMINI_API_KEY (or ANTHROPIC_API_KEY + LLM_PROVIDER=anthropic)
   ```
4. **Run locally:**
   ```bash
   # Live ATS fetch + LLM tailoring
   python -m src.main --max-jobs 2

   # Offline dry run using mock LLM & sample ATS fixtures (no API key needed)
   python -m src.main --max-jobs 2 --provider mock --use-fixtures --no-state-update
   ```

## GitHub Actions Setup (Safe for Public Repos!)

Because `data/experience_bank.md`, `.env`, and `*.docx` are gitignored, you can safely keep this repository **public** while running daily automated tailoring with your real personal CV details stored privately in GitHub Secrets.

Open **Settings → Secrets and variables → Actions** and configure:

### Required Secrets
| Secret | Required? | Purpose |
| :--- | :--- | :--- |
| `EXPERIENCE_BANK_MD` | Required (for public repos) | Full contents of your local `data/experience_bank.md` |
| `GEMINI_API_KEY` | Required if `LLM_PROVIDER=gemini` (default) | Google Gemini API key (`google-genai`) |
| `ANTHROPIC_API_KEY` | Required if `LLM_PROVIDER=anthropic` | Anthropic Claude API key (`anthropic`) |

### Optional Discovery & Notification Secrets
| Secret | Required? | Purpose |
| :--- | :--- | :--- |
| `SERPER_API_KEY` | Optional (Recommended) | Searches ALL public Greenhouse, Lever, Ashby, Workable, SmartRecruiters & Workday boards (2,500 free credits at serper.dev) |
| `ADZUNA_APP_ID` / `ADZUNA_APP_KEY` | Optional | Official Adzuna India multi-board aggregator API (250 free calls/day at developer.adzuna.com) |
| `TELEGRAM_BOT_TOKEN` | Optional | Telegram Bot API token for daily digest alerts |
| `TELEGRAM_CHAT_ID` | Optional | Target Telegram chat/user ID |
| `SLACK_WEBHOOK_URL` | Optional | Slack Incoming Webhook URL for daily digest posts |

### Optional Repository Variables (`Settings → Variables → Actions`)
| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `LLM_PROVIDER` | `gemini` | `gemini` or `anthropic` |
| `GEMINI_MODEL` | `gemini-3.8-flash` | Gemini model name (`gemini-3.8-flash` works on Free Tier) |
| `ANTHROPIC_MODEL` | `claude-3-5-sonnet-latest` | Anthropic model name |
| `MAX_JOBS` | `5` | Top ranked jobs tailored per daily run |
| `MAX_AGE_HOURS` | `48` | Freshness window for job postings |

> Also verify **Settings → Actions → General → Workflow permissions** is set to **Read and write permissions** so the workflow can commit updated `state/seen_jobs.json`.

## Triggering Manually

Go to **Actions → Daily Job Tailor Bot → Run workflow** to trigger an immediate run with custom `max_jobs`, `max_age_hours`, or `llm_provider`, then download the `tailored-resumes-YYYY-MM-DD` zip artifact containing your `.docx` resumes and `digest.md`.
