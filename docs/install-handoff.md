# Install and use Job Application Agent

The app runs in a browser on your own computer. This guide works as an attachment for Codex or Claude and as a manual setup guide for macOS, Windows, and desktop Linux. Each installation starts with an empty workspace. [Public GitHub repository](https://github.com/kanthchinthada-sys/job-application-agent)

## Give this to your coding agent

Attach this file to an agent with terminal access on the computer where you want the app to run. Send it this request:

> Install https://github.com/kanthchinthada-sys/job-application-agent from the `main` branch on this computer using the attached guide. Detect my operating system and reuse compatible tools that are already installed. Install missing prerequisites, the repository dependencies, and Playwright Chromium. Build the frontend, start the app on loopback, and run the smoke checks with fictional data. Keep the server running and give me the local URL and exact restart command. Tell me which checks passed and what requires my action. Ask which AI provider I want if I haven't specified one. I'll enter any passwords or API keys in the appropriate browser myself.

An agent running in a remote container installs the app in that container. Use an agent connected to your own computer if you want the app to run locally. The coding agent is only the installer. The app runs independently after setup, and its writing provider is configured in the app.

## 1. Install the prerequisites

Install only the missing tools.

| Tool | What to use |
| --- | --- |
| Git | Clones the project and lets you pull updates. [Git downloads](https://git-scm.com/downloads) |
| Python | Use **3.14** or **3.13** with `venv` and `pip`. The project declares 3.12 as its minimum. [Python downloads](https://www.python.org/downloads/) |
| Node.js and npm | Use **Node 24.15 or newer in the 24.x line** with its bundled npm. The locked Angular build also accepts Node **22.22.3 or newer in the 22.x line**, or **26.x**. [Node.js downloads](https://nodejs.org/en/download) |
| A desktop web browser | Use your usual browser for the app. The setup installs a separate Playwright-managed Chromium for PDF layout, PDF checks, and supported application forms. [Playwright browser setup](https://playwright.dev/python/docs/browsers) |
| One AI provider | Choose Claude API, OpenAI API, or local Ollama in step 4. Ordinary account setup, saving jobs, and browsing existing materials can start without AI. |

Codex and Claude Code plugins, MCP servers, Chrome extensions, Docker, and a separate database server are unnecessary for this setup. SQLite comes with Python. The commands below install the app's Python packages, Angular packages, and Chromium.

### macOS

If Homebrew is already available, an agent can install missing tools from this list. Use the version checks afterward. [Homebrew Node 24](https://formulae.brew.sh/formula/node@24) · [Homebrew Python 3.14](https://formulae.brew.sh/formula/python@3.14)

```bash
brew install git python@3.14 node@24
export PATH="$(brew --prefix node@24)/bin:$PATH"
git --version
python3.14 --version
node --version
npm --version
```

The `export` applies to this terminal window. Repeat it in a new window when rebuilding unless Node 24 is already on your PATH. With the official Python and Node installers, verify the same versions in a new terminal. If macOS prompts for Command Line Tools when you first run Git, finish that installer and run the version check again.

### Windows

Use **PowerShell** and a native Windows checkout. Install Git for Windows, Python 3.14, and a compatible Node.js LTS with the installers linked above or WinGet. For WinGet, use `winget search` and `winget show` to identify the official publisher and compatible release. Open a new PowerShell window after installing. [WinGet install documentation](https://learn.microsoft.com/en-us/windows/package-manager/winget/install)

```powershell
git --version
py -3.14 --version
node --version
npm.cmd --version
```

If `py` is unavailable, use `python --version` and substitute `python` for `py -3.14` in the environment creation command below, after confirming it selects a supported version. The explicit `npm.cmd` commands avoid PowerShell script execution policy issues.

### Linux

Install Git, a compatible Python with its `venv` package, and a compatible Node.js release from your distribution or the official Node.js download page. The distribution's default Node package can be older than Angular supports. If `python3 -m venv` reports that `ensurepip` is missing, install the distribution's virtual environment package for that interpreter, such as `python3-venv` on Ubuntu or Debian. [Python virtual environments](https://docs.python.org/3/library/venv.html) · [Node.js downloads](https://nodejs.org/en/download)

```bash
git --version
python3 --version
node --version
npm --version
```

A graphical desktop session is required for the visible Chromium window used by Auto-apply. A headless machine can run the server and headless PDF checks.

## 2. Clone and build

Run these commands in the parent folder where you want to keep the app. For an existing checkout, use that folder after checking `git remote -v` and `git status --short`. Keep any local edits.

### macOS or Linux

```bash
git clone --branch main https://github.com/kanthchinthada-sys/job-application-agent.git
cd job-application-agent
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pip check
.venv/bin/python -m playwright install chromium
(cd frontend && npm ci --no-audit --no-fund && npm run build)
```

On macOS with the Homebrew example in step 1, use `python3.14 -m venv .venv` if `python3` resolves to another version. On a Linux distribution supported by Playwright, run `.venv/bin/python -m playwright install --with-deps chromium` in place of the Chromium command if system browser libraries are missing. Your package manager may ask for administrator approval. [Playwright system dependencies](https://playwright.dev/python/docs/browsers#install-system-dependencies)

### Windows PowerShell

```powershell
git clone --branch main https://github.com/kanthchinthada-sys/job-application-agent.git
Set-Location job-application-agent
py -3.14 -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
& .\.venv\Scripts\python.exe -m pip check
& .\.venv\Scripts\python.exe -m playwright install chromium
Push-Location frontend
npm.cmd ci --no-audit --no-fund
npm.cmd run build
Pop-Location
```

Check that each command succeeded before continuing. The final build should produce `frontend/dist/frontend/browser/index.html`. Keep the app's virtual environment and data folder in this checkout. Every new installation should start with its own data.

## 3. Start the app and check it

Run the server from the repository root and leave that terminal open. An agent can use its background process manager if it persists after the task ends.

**macOS or Linux**

```bash
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

**Windows PowerShell**

```powershell
& .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

In a second terminal run `curl -fsS http://127.0.0.1:8000/health` on macOS or Linux, or `Invoke-RestMethod http://127.0.0.1:8000/health | ConvertTo-Json -Depth 5` in PowerShell. Expect HTTP 200, `angular_screen: true`, and `checks.database.ok: true`. The public health endpoint checks the installation's default Ollama connection. It can say `degraded` on a cloud-only installation even after your account's provider is working. Check the app's signed-in AI status for the account-level result.

Open [the app](http://127.0.0.1:8000/ui/) and choose **Create account**. Pick your own username and a password of at least eight characters. All credentials go in local browser fields. A fresh install has no earlier data to import. **Bring in existing local data** is for the owner of an older installation with a backup to recover.

If another app already uses port 8000, choose a free port instead of stopping an unrelated service. Set `PORT=8001` before the command on macOS or Linux or `$env:PORT = '8001'` in PowerShell, and replace `--port 8000` and the browser URLs with 8001.

## 4. Choose the app's AI provider

### Claude or OpenAI

1. Sign in to the provider's API console, make sure API billing or credits are available, and create your own key. [Anthropic Console](https://console.anthropic.com/) · [OpenAI API keys](https://platform.openai.com/api-keys)
2. In the app, open **Profile → AI provider**. Choose **Claude** or **OpenAI**, paste your key in the **API key** field, and click **Save**. Your coding agent's sign-in and your chat subscription are separate from API access.
3. Wait for the app to confirm the provider and verify the signed-in AI status. Generation calls are billed by that provider. The provider receives the posting and the parts of your profile needed by the feature. Keep the key out of chat, terminal history, screenshots, and Git.

### Local Ollama

1. Install Ollama for your operating system and start its desktop app, or start `ollama serve` in a separate terminal if the service isn't already running. [Ollama installer](https://ollama.com/download)
2. Download the app's default model, then check that it appears locally. The model download is about 5.2 GB. [Qwen3 8B model](https://ollama.com/library/qwen3:8b)

   ```bash
   ollama pull qwen3:8b
   ollama list
   ```

3. Under **Profile → AI provider**, select **Local model (Ollama, free)** and save. The local model uses the computer's resources and can take longer to generate. If you install a different model, set `OLLAMA_MODEL` in your local `.env` to the exact downloaded tag and restart the app.

## 5. Try one application

1. **Profile**. Upload a text-based PDF, DOCX, or plain-text résumé, or paste the résumé text. Review your contact details, dates, employers, roles, and bullets before selecting **Save as my profile**. A scan without selectable text can be pasted as text after OCR. For a demo, use the **Load fictional example** control and **Save profile** in a separate test account.
2. **Experience Bank**. Keep examples under the employer or project where the work happened. Confirm tools, responsibilities, and outcomes before marking a record verified. Verified records improve how precisely the app can tailor your résumé.
3. **Find jobs**. Enter a title, country, and date range, then search. Start with the built-in sources. Use **+ Add job → Import from link** for a posting you already found. If a site blocks the import or returns an incomplete posting, use **Paste description** and review the saved title, employer, and technical requirements.
4. **Prepare application → Documents**. Generate the résumé and cover letter together or individually. Review both. If a document fails, use its **Retry** action. Open the résumé and use **Download PDF** and **Check exported PDF** to verify the final layout and text. The **Print** view also lets you use your browser's Save as PDF option.
5. **Job & skill match**. Review the technical requirements and suggested bullets. Enable existing verified evidence or confirm a proposal only when it describes work you actually did at that employer. Select the relevant bullets and generate one new résumé version. Conditional proposals await confirmation and do not count as evidence.
6. **Apply when ready**. A manual application is available for any posting. For eligible hosted forms, **Documents → Auto-apply** uses the direct employer link and the selected document versions. Review everything before approving a real submission. Employer sign-in, CAPTCHA, verification, consent, and unfamiliar questions may need your input. If a submission result is uncertain, check the employer's portal or email before trying again. [Auto-apply workflow](https://github.com/kanthchinthada-sys/job-application-agent#auto-apply-from-the-local-app)

## 6. Add optional job-search integrations

Built-in sources and pasted postings need no search keys. Copy `.env.example` to `.env` only when you want additional sources or other settings. Use `cp .env.example .env` on macOS or Linux or `Copy-Item .env.example .env` in PowerShell, skipping the copy if `.env` already exists. Fill in only the services you choose, then restart the app.

| Integration | Settings in `.env` |
| --- | --- |
| JSearch | `JSEARCH_API_KEY` from OpenWeb Ninja or RapidAPI. |
| Adzuna | `ADZUNA_APP_ID` and `ADZUNA_APP_KEY`. |
| Jooble | `JOOBLE_API_KEY`. |
| Apify | `APIFY_API_TOKEN` and, if desired, the limits in `.env.example`. **Search career sites (Apify)** can spend credits. |

Treat `.env`, account databases, browser profiles, logs, and generated résumés as private. The account data and local configuration are excluded from Git. Review the template and provider terms before enabling an integration. [Configuration template](https://github.com/kanthchinthada-sys/job-application-agent/blob/main/.env.example) · [Apify guide](https://github.com/kanthchinthada-sys/job-application-agent/blob/main/docs/apify.md)

## 7. Verify the install before handing it back

For someone using an agent, ask for the local URL, checkout path, commit, and short results for each of these checks.

1. The Python dependency check and Angular build pass. Verify the running server serves the new UI and the database health check passes.
2. The login screen loads, and a test account can save a fictional profile. If no provider is configured, report live AI generation as pending.
3. Run the focused browser checks below. They launch Playwright's Chromium and test sign-in, résumé rendering, and the assisted-apply flow using fictional accounts, postings, an AI stub, and test forms. These checks need no paid API calls or real applications.

   **macOS or Linux**

   ```bash
   .venv/bin/python -m pytest -q
   .venv/bin/python -m pytest -q -m e2e tests/e2e/test_sign_in.py tests/e2e/test_resume_pages.py tests/e2e/test_assisted_apply.py
   ```

   **Windows PowerShell**

   ```powershell
   & .\.venv\Scripts\python.exe -m pytest -q
   & .\.venv\Scripts\python.exe -m pytest -q -m e2e tests/e2e/test_sign_in.py tests/e2e/test_resume_pages.py tests/e2e/test_assisted_apply.py
   ```

   To run the full browser suite, omit the three test file paths. If a check fails, record the failing test name and the exact error so you can distinguish an install problem from a workflow failure.

4. After the user configures their provider, try one fictional résumé and cover letter in the running app. With the fictional profile saved, paste the example below using **+ Add job → Paste description** and choose **Prepare application**. Verify the PDF opens and **Check exported PDF** completes. A live test with a cloud provider sends fictional data to that provider and may use credits. Use the test forms above to check application handling.

   ```text
   Quality Engineer (FICTIONAL)
   Example Shop (fictional) · Remote, Canada

   Requirements
   - Validate REST APIs and write automated regression tests in Python and pytest.
   ```

## Restart, update, and troubleshoot

**Restart.** Press **Ctrl+C** in the server terminal, ideally when document generation and application runs are idle. Run the same start command from the repo root and reload the local URL. Account data survives a restart.

**Update.** Stop the app, back up `data/` and your local `.env` if present, and check `git status --short`. When the checkout is clean, run `git pull --ff-only`. Repeat the dependency, Chromium, and frontend commands from step 2 starting at the package installation step, then start the app again. Use the original install folder to retain your workspace.

| Symptom | What to check |
| --- | --- |
| `git`, `python3`, `py`, or `npm` is missing | Open a new terminal after installation and check PATH. On Windows, try `npm.cmd`. On macOS with Homebrew's versioned Node, repeat the PATH command in step 1. |
| Angular reports `EBADENGINE` or refuses to build | Check `node --version` in the terminal that runs the build. Select a compatible release, then rerun `npm ci` and `npm run build` inside `frontend/`. |
| `/ui/` is blank or missing | Confirm the build produced `frontend/dist/frontend/browser/index.html`, restart the server, and check `angular_screen` in `/health`. Open the full `/ui/` URL. |
| Chromium executable or shared libraries are missing | Run the Chromium installation command again from the same virtual environment and OS user that run the app. On supported Linux distributions use `--with-deps` for missing libraries. If a managed network blocks the download, use your organization's approved network configuration. |
| Cloud key rejected, model unavailable, or no credits | Verify the key belongs to the selected provider and project, check billing and access to the model named in the error, then save again. Keep the exact error text and omit the key when asking for help. |
| Ollama is offline or the model is missing | Start Ollama, check `ollama list`, and confirm the configured tag matches the installed model. Retry one document after the provider shows ready. |
| Find jobs returns nothing | Widen the date range, confirm the country and title, and check which sources answered. Paste the posting into **Add job** when necessary. Free and paid providers can have different coverage and quotas. |
| PDF fails or pagination differs | Verify Chromium and use **Check exported PDF**. In browser print settings, turn off any browser-added headers and footers and review the page preview. |
| A real career form pauses or cannot be filled | Confirm the direct employer URL and answer or complete the prompt in the browser. Use manual completion for unsupported forms. |
| Logout, wrong account, or unexpected empty workspace | Verify the port, checkout directory, and signed-in username. Each local account has its own workspace. The app stores those workspaces under `data/users/`. |

If a check still fails, give your agent the operating system, Python and Node versions, commit, failed command, and exact error. Server details are in the terminal and `data/logs/`. Share only the relevant lines after removing credentials and personal information.
