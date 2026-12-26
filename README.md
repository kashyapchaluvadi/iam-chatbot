# IAM Assistant

A chatbot that answers questions about **Identity and Access Management (IAM)**, with
**Microsoft Active Directory (AD DS)** and **Microsoft Entra ID** documentation as its main source.
Users log in with their Gmail address and a one-time code, and an administrator receives a
daily activity report by email.

> College term project. Content source: Microsoft Learn documentation
> ([MicrosoftDocs/entra-docs](https://github.com/MicrosoftDocs/entra-docs) and
> [MicrosoftDocs/windowsserverdocs](https://github.com/MicrosoftDocs/windowsserverdocs)).
> The documentation is not stored in this repository; you download it in step 3 below.

## Features

- Answers from the Microsoft documentation, with **source links** and **screenshots** from the docs
- Other IAM questions are answered from general knowledge and **clearly labelled** as not coming from the documentation
- Questions that are not about IAM are politely declined
- **Passwordless login:** enter a Gmail address, receive a 6-digit code by email, log in
  (codes expire after 5 minutes, 5 wrong attempts per code, one code per minute per email)
- Daily question limit per user (default 20 per 24 hours, the administrator is exempt)
- All logins and questions are logged; a **daily report** with a CSV attachment is emailed to the administrator
- Dark navy and teal theme with an IAM-themed background picture

## How it works (RAG: retrieval-augmented generation)

1. `ingest.py` splits the Markdown documentation into small chunks and stores them in a local ChromaDB index.
2. When a user asks a question, the most relevant chunks are retrieved.
3. The Gemini model writes the answer from those chunks, and the app shows the source links and images.
4. If the documentation has nothing relevant, the model answers from general knowledge with a warning label.

## Technology

Python 3.12, Streamlit, ChromaDB, Google Gemini API (free tier), SQLite, Gmail SMTP.

## Project files

| File | Purpose |
|---|---|
| `app.py` | The web app: login page and chatbot |
| `auth.py` | Email one-time-code login, limits and activity log |
| `ingest.py` | Builds the searchable index from the documentation |
| `send_report.py` | Emails the daily activity report to the administrator |
| `run_report.bat` | Used by Windows Task Scheduler to run the report |
| `background.svg` | Background picture |
| `.streamlit/config.toml` | Colour theme |
| `.env.example` | Template for your private settings |

## Setup (Windows)

### 1. Install the tools
Python 3.12, Git and VS Code.

### 2. Create the environment
```powershell
py -V:3.12 -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
```
If PowerShell blocks the script, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once.

### 3. Download the Microsoft documentation
```powershell
mkdir docs_src
cd docs_src
git clone --depth 1 --filter=blob:none --sparse https://github.com/MicrosoftDocs/entra-docs.git
cd entra-docs
git sparse-checkout set docs/identity
cd ..
git clone --depth 1 --filter=blob:none --sparse https://github.com/MicrosoftDocs/windowsserverdocs.git
cd windowsserverdocs
git sparse-checkout set WindowsServerDocs/identity/ad-ds
cd ..\..
```

### 4. Add your settings
Copy `.env.example` to `.env` and fill in:
- a free **Gemini API key** from https://aistudio.google.com/apikey
- a **Gmail account for sending** codes, with 2-Step Verification on and an **App Password**
  (https://myaccount.google.com/apppasswords)
- the **administrator's** email address

### 5. Build the index (once, takes a while)
```powershell
python ingest.py
```

### 6. Run the app
```powershell
streamlit run app.py
```
Open http://localhost:8501

### 7. Daily report (optional)
Test it with `python send_report.py`, then schedule `run_report.bat` in Windows Task Scheduler.

## Limitations

- The documentation is a snapshot from the day it was downloaded.
- Only Entra ID and AD DS documentation is indexed; other IAM topics use general knowledge.
- Live web search needs a paid Google plan, so it is switched off by default.
- The free Gemini tier limits how many requests can be made per minute.
- Runs locally; it is not deployed online.

## Security notes

- Never publish `.env` or `users.db`. They are listed in `.gitignore`.
- Questions are logged and visible to the administrator. Users are warned not to enter passwords or private tenant data.

## Credits

Microsoft Learn documentation, Streamlit, ChromaDB, Google Gemini.
This project is for education and is not affiliated with or endorsed by Microsoft.
