# Client Research & Meeting Preparation Agent

A Streamlit MVP that researches a public company website and web search results, then creates a cited meeting brief and one-page PDF. Research is organized in a LangGraph workflow. The app uses Groq (`openai/gpt-oss-120b` by default), Tavily basic search when `TAVILY_API_KEY` is set (falling back to `ddgs` if missing, credits are exhausted, or Tavily is unavailable), and optional Supabase for read-only share links.

## Requirements

Python 3.11 or newer. No Docker, browser automation, or local model service is used.

## Windows setup

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
Copy-Item .env.example .env
```

Open `.env` and set `GROQ_API_KEY`. Run `streamlit run streamlit_app.py`.

## macOS/Linux setup

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
cp .env.example .env
```

Set `GROQ_API_KEY` in `.env`, then run `streamlit run streamlit_app.py`.

You can use `.streamlit/secrets.toml` instead of `.env`; copy `.streamlit/secrets.toml.example` and add values. Never commit either real secrets file. `GROQ_MODEL` defaults to `openai/gpt-oss-120b`. Add `TAVILY_API_KEY` to enable Tavily; without it the app uses `ddgs`. Each report is limited to 15 search calls and 20 extracted pages. Search and page extracts are cached in process during development. The report displays Tavily credits used (zero when using `ddgs`).

## Supabase share links

1. Create a Supabase project and run `schema.sql` in its SQL editor.
2. Put the project URL in `SUPABASE_URL` and the server-side secret/service-role key in `SUPABASE_SECRET_KEY`, locally in `.env`/Streamlit secrets or in Community Cloud secrets.
3. Set `APP_BASE_URL` to the deployed app URL (locally it defaults to `http://localhost:8501`).

The reports table has RLS enabled and no client policies. The app uses the secret key only on the server. Without Supabase, research and PDF download still work; links are disabled and reports live only in the current app session.

## Streamlit Community Cloud

Push the repository to a Git host yourself, create a Community Cloud app pointing to `streamlit_app.py`, and set the secrets in the app's Secrets panel using the TOML keys from `.streamlit/secrets.toml.example`. Include `GROQ_API_KEY`, `APP_BASE_URL`, `GROQ_TPM_LIMIT` (optional; defaults to 8000), and optional `TAVILY_API_KEY` and Supabase values. Do not commit real credentials.

## Offerings

Edit `offerings.yaml` with confirmed offerings before using this in sales. Placeholder entries are marked TODO. The model is instructed to use “No confirmed offering match” where there is no fit; do not treat placeholder text as an approved offering.

## Tests

`pytest` runs tests with mocked search, Groq, and Supabase. The app also performs URL validation, blocks private/local host addresses, rechecks redirect targets, and treats page content as untrusted text. Web content is never supplied as instructions to the model.

## Email briefs (Brevo)

Optional. When `BREVO_API_KEY` and `EMAIL_SENDER` are set, the form shows **Email the brief to** and **Send it on the meeting morning**, and each brief has an **Email** button that sends it immediately. Emails include the summary, use cases with the matched Nagarro offering, a link to the shared brief, and the PDF attached.

1. Create a free Brevo account, verify a sender address (Senders, Domains & Dedicated IPs → Senders), and create an API key (SMTP & API → API keys).
2. Run the updated `schema.sql` in Supabase to create the `scheduled_emails` table.
3. Add `BREVO_API_KEY`, `EMAIL_SENDER` (the verified address) and optionally `EMAIL_SENDER_NAME`, `EMAIL_ALLOWED_DOMAINS` (e.g. `nagarro.com`, recommended for a public app) to `.env` / Streamlit secrets.
4. Meeting-morning emails are sent by `.github/workflows/morning-brief-emails.yml` at 07:00 IST. In GitHub → Settings → Secrets and variables → Actions, add secrets `SUPABASE_URL`, `SUPABASE_SECRET_KEY`, `BREVO_API_KEY`, `EMAIL_SENDER`, and variables `APP_BASE_URL` and `EMAIL_SENDER_NAME`. Use **Actions → Morning brief emails → Run workflow** to test it.

If the meeting date is today when the brief is created, the email is sent immediately instead of being scheduled. Failed sends are recorded in `scheduled_emails.last_error` and retried the next morning once.
