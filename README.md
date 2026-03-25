# AgentForge

AgentForge is a Windows-first Electron desktop app with a FastAPI backend that turns a natural-language app brief into a packaged Python desktop utility. It routes each job through an AI agent pipeline, validates the generated project with a real self-test path, packages it with PyInstaller, and exposes the final `.exe` for download.

## Stack

- Desktop shell: Electron
- Renderer: React + Vite
- Backend API: FastAPI
- LLM routing: Gemini primary, Groq fallback
- Generated app packaging: PyInstaller

## Supported Outputs

AgentForge generates local Python tools in these formats:

- CLI apps
- `tkinter` desktop apps
- `customtkinter` desktop apps

It does not generate web apps, mobile apps, or multi-service systems in this version.

## Build Modes

- `simple`
  - Fastest path. GUI builds stay on `tkinter` for the lightest packaging flow.
- `moderate`
  - Balanced path. GUI builds target `customtkinter` for a cleaner desktop finish.
- `complex`
  - Highest polish. Still targets `customtkinter`, but pushes harder on UI refinement and feature depth.

## Prerequisites

- Windows 10 or Windows 11
- Python 3.11+ installed locally
- Node.js 20+ and npm
- Internet access for Gemini and Groq API calls
- At least one valid provider key

Tested locally with:

- Python `3.14.2`
- Node `24.13.0`
- npm `11.6.2`

## Project Layout

```text
AgentForge/
├── .env.example
├── README.md
├── backend/
│   ├── main.py
│   ├── llm_manager.py
│   ├── orchestrator.py
│   ├── config_store.py
│   ├── requirements.txt
│   └── agents/
└── electron-app/
    ├── main.js
    ├── preload.js
    ├── package.json
    ├── scripts/build-backend.js
    └── src/
```

## Configuration

Copy the template before running:

```powershell
cd C:\Users\KRANTHI\Desktop\Projects\AgentForge
Copy-Item .env.example .env
```

Environment variables:

- `GEMINI_API_KEY`
  - Optional single Gemini key.
- `GEMINI_API_KEYS`
  - Optional multi-key Gemini fallback chain. Separate values with new lines or commas.
- `GROQ_API_KEY`
  - Optional single Groq key.
- `GROQ_API_KEYS`
  - Optional multi-key Groq fallback chain. Separate values with new lines or commas.
- `AGENTFORGE_GEMINI_MODELS`
  - Deprecated. AgentForge now enforces `gemini-3-flash-preview` for Gemini calls.
- `AGENTFORGE_GROQ_MODELS`
  - Optional comma-separated Groq model override list.
- `AGENTFORGE_PORT`
  - Backend port when running the backend directly.
- `AGENTFORGE_PYTHON_BIN`
  - Optional Python executable used by Electron in development when it spawns `backend/main.py`.
- `AGENTFORGE_PYTHON_EXE`
  - Optional Python executable the backend uses when it validates and packages generated apps.

## Install Dependencies

### Backend

```powershell
cd C:\Users\KRANTHI\Desktop\Projects\AgentForge
python -m venv backend\.venv
.\backend\.venv\Scripts\python.exe -m pip install --upgrade pip
.\backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
```

### Electron / React

```powershell
cd C:\Users\KRANTHI\Desktop\Projects\AgentForge\electron-app
npm install
```

## Run In Development

### Recommended: full desktop app

```powershell
cd C:\Users\KRANTHI\Desktop\Projects\AgentForge
$env:AGENTFORGE_PYTHON_BIN = (Resolve-Path .\backend\.venv\Scripts\python.exe)
cd .\electron-app
npm run dev
```

What this does:

- Starts the Vite renderer on `http://127.0.0.1:5173`
- Starts Electron
- Electron chooses a free localhost port
- Electron spawns the FastAPI backend automatically
- The app window opens after the backend health check passes

### Backend only

```powershell
cd C:\Users\KRANTHI\Desktop\Projects\AgentForge\backend
..\backend\.venv\Scripts\python.exe main.py
```

Default backend endpoint:

```text
http://127.0.0.1:8000
```

Useful API routes:

- `GET /api/health`
- `GET /api/settings/api-keys`
- `POST /api/settings/api-keys`
- `POST /api/settings/test-llm`
- `POST /api/generate`
- `GET /api/status/{task_id}`
- `POST /api/cancel/{task_id}`
- `GET /api/download/{task_id}`

## Using The Desktop App

1. Launch AgentForge.
2. Open the `Settings` drawer from the top-right corner.
3. Paste one or more Gemini keys, one per line, and optionally add Groq fallback keys.
4. Click `Save Keys`.
5. Click `Test Providers` to verify the configured chain.
6. Pick a build mode: `simple`, `moderate`, or `complex`.
7. Enter the app brief in the main build specification editor.
8. Click `Forge Application`.
9. Watch the live forge monitor popup for stage progress, provider routing, and detailed internal events.
10. Use the top-right stop control in the forge monitor if you need to cancel an active build.
11. When the task reaches `done`, click `Download Executable`.

## Agent Pipeline

Each job runs through:

1. Architect
2. Coder
3. Tester
4. Builder
5. Packager

The tester now requires generated apps to expose `python main.py --self-test` and checks for the success marker `SELF_TEST: PASS` before packaging continues.

## Saved Settings And Artifacts

Saved provider settings:

```text
%APPDATA%\AgentForge\settings.json
```

Generated artifacts:

```text
%APPDATA%\AgentForge\artifacts\<task_id>\
```

Each task artifact folder contains:

- The generated executable
- `manifest.json`
- `generated_files.json`

## Build The Desktop Executable

```powershell
cd C:\Users\KRANTHI\Desktop\Projects\AgentForge\electron-app
npm run dist
```

This build:

- Builds the React renderer
- Creates an isolated backend build virtual environment at `backend\.build-venv`
- Installs backend packaging dependencies automatically
- Builds `backend\dist\agentforge-backend.exe`
- Bundles that backend executable inside the Electron app
- Produces the desktop wrapper executable

Final desktop artifact:

```text
AgentForge\electron-app\release\AgentForge-1.0.0-x64.exe
```

Bundled backend artifact:

```text
AgentForge\backend\dist\agentforge-backend.exe
```

## Troubleshooting

### Electron dev mode cannot start the backend

Set `AGENTFORGE_PYTHON_BIN` before `npm run dev`:

```powershell
$env:AGENTFORGE_PYTHON_BIN = "C:\path\to\python.exe"
```

### Generated app packaging fails because Python cannot be found

Set `AGENTFORGE_PYTHON_EXE`:

```powershell
$env:AGENTFORGE_PYTHON_EXE = "C:\path\to\python.exe"
```

### Desktop EXE build fails during backend packaging

Use Python `3.10` to `3.13` for `npm run build:backend` and `npm run dist`.
If your default `python` points to `3.14+`, set a supported interpreter explicitly:

```powershell
$env:AGENTFORGE_PYTHON_BIN = "C:\path\to\python312\python.exe"
cd C:\Users\KRANTHI\Desktop\Projects\AgentForge\electron-app
npm run dist
```

### Provider testing fails

Check that:

- At least one valid Gemini or Groq key is saved
- Internet access is available
- The saved key chain is valid

### Packaging is slow on first run

Expected. The backend creates isolated environments, installs generated-app dependencies, validates the project, and then packages it.

## Notes

- Provider order is Gemini first, then Groq.
- AI app generation is hard-locked to Gemini model `gemini-3-flash-preview` and rejects `v1beta` Gemini endpoints.
- Keys are snapshotted per task, so mid-run key edits do not mutate active jobs.
- AgentForge uses HTTP polling for progress in v1, not SSE or WebSockets.
