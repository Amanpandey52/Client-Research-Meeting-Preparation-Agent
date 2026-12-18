# Demo guide: run a client brief on your laptop

## Before the demo

Install Python 3.11+ and get a Groq API key from the Groq console. Keep the key private; do not send it in chat or email.

## First run (with Claude Code)

1. Open the project folder in Claude Code.
2. Ask Claude Code to open the README and follow the Windows or Mac setup steps. It should create a virtual environment and install `requirements.txt`.
3. Copy `.env.example` to `.env` (Windows: `Copy-Item .env.example .env`; Mac: `cp .env.example .env`).
4. Open `.env` in a text editor. Add your `GROQ_API_KEY`. Save it.
5. In the project terminal, run `streamlit run streamlit_app.py`.
6. Open the local address Streamlit prints, enter a public company name and website, and choose Research company.
7. Review the source links, gaps, and assumptions. Download the PDF. If Supabase has been configured, copy the read-only share link.

## To share a report

Ask the app owner to configure Supabase for the project before the demo. Without Supabase, the app explains that sharing is off and still offers the PDF. With Supabase, a long random report ID is saved and the link displays that same report without rerunning research. Treat report links as confidential if their content is sensitive.

## Common fixes

- **Missing Groq key:** confirm `GROQ_API_KEY` in `.env`; never paste it into the app or a chat.
- **Search is empty:** check internet access or ask the owner whether SearXNG is configured. Search failures are shown as report gaps.
- **Tavily credits used:** each report shows credits reported by Tavily. The app uses basic search and falls back to `ddgs` when Tavily is unavailable or out of credits.
- **Website blocked:** use a public `https://` company site. Local, private, login-only, paywalled, and CAPTCHA-protected pages are not supported.
- **Share link unavailable:** confirm `SUPABASE_URL`, `SUPABASE_SECRET_KEY`, and that `schema.sql` was run. Restart Streamlit after changing `.env`.
- **Dependency/install error:** make sure Python 3.11+ is active, then run `pip install -r requirements.txt` again.
