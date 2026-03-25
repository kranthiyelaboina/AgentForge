const { app, BrowserWindow, dialog, ipcMain, shell } = require("electron");
const { spawn } = require("child_process");
const net = require("net");
const path = require("path");
const fs = require("fs");

const isDev = process.env.NODE_ENV === "development";
const rendererUrl = "http://127.0.0.1:5173";

let mainWindow = null;
let backendProcess = null;
let backendUrl = "";
let quitting = false;

function logBackendOutput(label, chunk) {
  const message = chunk.toString().trim();
  if (message) {
    console.log(`[${label}] ${message}`);
  }
}

function getPackagedBackendPath() {
  return path.join(process.resourcesPath, "backend", "agentforge-backend.exe");
}

function getBackendLaunchOptions() {
  if (isDev) {
    const backendScript = path.join(__dirname, "..", "backend", "main.py");
    const backendCwd = path.dirname(backendScript);
    return [
      { command: process.env.AGENTFORGE_PYTHON_BIN || "python", args: [backendScript], cwd: backendCwd },
      { command: "py", args: ["-3", backendScript], cwd: backendCwd }
    ];
  }

  const backendExecutable = getPackagedBackendPath();
  if (!fs.existsSync(backendExecutable)) {
    throw new Error(`Bundled backend executable not found at ${backendExecutable}`);
  }
  return [{ command: backendExecutable, args: [], cwd: path.dirname(backendExecutable) }];
}

function getFreePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.unref();
    server.on("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const address = server.address();
      server.close(() => resolve(address.port));
    });
  });
}

async function waitForBackendReady(url, timeoutMs = 45000) {
  const startedAt = Date.now();
  while (Date.now() - startedAt < timeoutMs) {
    try {
      const response = await fetch(`${url}/api/health`);
      if (response.ok) {
        return;
      }
    } catch (error) {
      void error;
    }
    await new Promise((resolve) => setTimeout(resolve, 750));
  }
  throw new Error(`Backend did not become ready within ${timeoutMs}ms.`);
}

function launchBackendWithSpec(spec, port) {
  return new Promise((resolve, reject) => {
    const child = spawn(spec.command, spec.args, {
      cwd: spec.cwd,
      env: {
        ...process.env,
        AGENTFORGE_PORT: String(port),
        PYTHONUNBUFFERED: "1"
      },
      stdio: ["ignore", "pipe", "pipe"],
      windowsHide: true
    });

    let settled = false;
    child.once("error", (error) => {
      if (!settled) {
        settled = true;
        reject(error);
      }
    });

    child.stdout?.on("data", (chunk) => logBackendOutput("backend", chunk));
    child.stderr?.on("data", (chunk) => logBackendOutput("backend:error", chunk));

    child.once("spawn", () => {
      if (!settled) {
        settled = true;
        resolve(child);
      }
    });
  });
}

async function startBackend() {
  const port = await getFreePort();
  backendUrl = `http://127.0.0.1:${port}`;
  const launchSpecs = getBackendLaunchOptions();

  let lastError = null;
  for (const spec of launchSpecs) {
    try {
      backendProcess = await launchBackendWithSpec(spec, port);
      backendProcess.once("exit", (code, signal) => {
        if (!quitting && code !== 0) {
          const message = `AgentForge backend exited unexpectedly (code: ${code}, signal: ${signal || "none"}).`;
          console.error(message);
          if (mainWindow && !mainWindow.isDestroyed()) {
            dialog.showErrorBox("Backend Error", message);
          }
        }
      });
      await waitForBackendReady(backendUrl);
      return;
    } catch (error) {
      lastError = error;
      if (backendProcess && !backendProcess.killed) {
        backendProcess.kill();
      }
      backendProcess = null;
    }
  }

  throw lastError || new Error("Unable to start the AgentForge backend.");
}

function stopBackend() {
  if (!backendProcess || backendProcess.killed) {
    return;
  }

  backendProcess.kill();
  setTimeout(() => {
    if (backendProcess && !backendProcess.killed && backendProcess.pid) {
      spawn("taskkill", ["/pid", String(backendProcess.pid), "/t", "/f"], {
        windowsHide: true
      });
    }
  }, 2000);
}

async function createMainWindow() {
  process.env.AGENTFORGE_BACKEND_URL = backendUrl;

  mainWindow = new BrowserWindow({
    width: 1440,
    height: 980,
    minWidth: 1200,
    minHeight: 820,
    show: false,
    title: "AgentForge",
    backgroundColor: "#080b14",
    autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: false
    }
  });

  mainWindow.once("ready-to-show", () => {
    mainWindow.show();
  });

  if (isDev) {
    await mainWindow.loadURL(rendererUrl);
    mainWindow.webContents.openDevTools({ mode: "detach" });
  } else {
    await mainWindow.loadFile(path.join(__dirname, "dist", "index.html"));
  }
}

function registerIpcHandlers() {
  ipcMain.handle("get-backend-base-url", () => backendUrl);
  ipcMain.handle("download-artifact", async (_event, taskId) => {
    const url = `${backendUrl}/api/download/${taskId}`;
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.webContents.downloadURL(url);
      return { ok: true };
    }
    await shell.openExternal(url);
    return { ok: true };
  });
  ipcMain.handle("open-external", async (_event, url) => {
    await shell.openExternal(url);
    return { ok: true };
  });
}

async function bootstrap() {
  await app.whenReady();
  registerIpcHandlers();
  await startBackend();
  await createMainWindow();

  app.on("activate", async () => {
    if (BrowserWindow.getAllWindows().length === 0) {
      await createMainWindow();
    }
  });
}

app.on("before-quit", () => {
  quitting = true;
  stopBackend();
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") {
    app.quit();
  }
});

bootstrap().catch((error) => {
  console.error(error);
  dialog.showErrorBox("AgentForge Startup Failed", String(error));
  app.quit();
});
