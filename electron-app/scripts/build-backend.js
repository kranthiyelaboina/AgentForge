const { spawnSync } = require("child_process");
const fs = require("fs");
const path = require("path");

const backendDir = path.resolve(__dirname, "..", "..", "backend");
const requirementsPath = path.join(backendDir, "requirements.txt");
const venvDir = path.join(backendDir, ".build-venv");
const buildDir = path.join(backendDir, "build");
const distDir = path.join(backendDir, "dist");
const specDir = path.join(backendDir, "spec");
const backendEntry = path.join(backendDir, "main.py");

function run(command, args, options = {}) {
  const result = spawnSync(command, args, {
    cwd: backendDir,
    stdio: "inherit",
    windowsHide: true,
    ...options
  });

  if (result.error) {
    throw result.error;
  }
  if (result.status !== 0) {
    throw new Error(`Command failed: ${command} ${args.join(" ")}`);
  }
}

function tryCommand(command, args) {
  const result = spawnSync(command, args, {
    cwd: backendDir,
    stdio: "ignore",
    windowsHide: true
  });
  return !result.error && result.status === 0;
}

function parseMajorMinor(versionText) {
  const match = /^([0-9]+)\.([0-9]+)/.exec(String(versionText).trim());
  if (!match) {
    return null;
  }
  return {
    major: Number(match[1]),
    minor: Number(match[2])
  };
}

function getPythonVersion(command, baseArgs = []) {
  const result = spawnSync(command, [...baseArgs, "-c", "import sys; print(f'{sys.version_info[0]}.{sys.version_info[1]}')"], {
    cwd: backendDir,
    windowsHide: true,
    encoding: "utf8"
  });
  if (result.error || result.status !== 0) {
    return null;
  }
  return parseMajorMinor(result.stdout || "");
}

function isSupportedBuildPython(version) {
  if (!version) {
    return false;
  }
  return version.major === 3 && version.minor >= 10 && version.minor <= 13;
}

function resolvePythonCommand() {
  const candidates = [];
  if (process.env.AGENTFORGE_PYTHON_BIN) {
    candidates.push([process.env.AGENTFORGE_PYTHON_BIN, []]);
  }
  candidates.push(["py", ["-3.13"]]);
  candidates.push(["py", ["-3.12"]]);
  candidates.push(["python", []]);
  candidates.push(["py", ["-3"]]);

  const discoveredVersions = [];

  for (const [command, baseArgs] of candidates) {
    if (!tryCommand(command, [...baseArgs, "--version"])) {
      continue;
    }

    const version = getPythonVersion(command, baseArgs);
    if (version) {
      discoveredVersions.push(`${command} ${baseArgs.join(" ")}`.trim() + ` -> ${version.major}.${version.minor}`);
    }

    if (isSupportedBuildPython(version)) {
      return { command, baseArgs };
    }
  }

  throw new Error(
    "No supported Python interpreter found for backend EXE build. "
    + "Use Python 3.10-3.13 and set AGENTFORGE_PYTHON_BIN if needed. "
    + (discoveredVersions.length ? `Detected runtimes: ${discoveredVersions.join("; ")}.` : "No Python runtime was detected.")
  );
}

function getVenvPython() {
  if (process.platform === "win32") {
    return path.join(venvDir, "Scripts", "python.exe");
  }
  return path.join(venvDir, "bin", "python");
}

function ensureDirectories() {
  fs.mkdirSync(buildDir, { recursive: true });
  fs.mkdirSync(distDir, { recursive: true });
  fs.mkdirSync(specDir, { recursive: true });
}

function cleanupBrokenPipArtifacts() {
  const sitePackagesDir = process.platform === "win32"
    ? path.join(venvDir, "Lib", "site-packages")
    : path.join(venvDir, "lib");

  if (!fs.existsSync(sitePackagesDir)) {
    return;
  }

  const stack = [sitePackagesDir];
  while (stack.length) {
    const current = stack.pop();
    if (!current || !fs.existsSync(current)) {
      continue;
    }

    const entries = fs.readdirSync(current, { withFileTypes: true });
    for (const entry of entries) {
      const fullPath = path.join(current, entry.name);
      if (entry.isDirectory()) {
        if (entry.name.startsWith("~")) {
          fs.rmSync(fullPath, { recursive: true, force: true });
          continue;
        }
        stack.push(fullPath);
      } else if (entry.isFile() && entry.name.startsWith("~")) {
        fs.rmSync(fullPath, { force: true });
      }
    }
  }
}

function createVenv(python) {
  console.log("Creating isolated backend build virtual environment...");
  run(python.command, [...python.baseArgs, "-m", "venv", venvDir]);
}

function ensurePipAvailable(venvPython, python) {
  if (tryCommand(venvPython, ["-m", "pip", "--version"])) {
    return;
  }

  console.log("Bootstrapping pip in backend build virtual environment...");
  try {
    run(venvPython, ["-m", "ensurepip", "--upgrade"]);
  } catch (error) {
    console.log("ensurepip failed. Recreating backend build virtual environment...");
    fs.rmSync(venvDir, { recursive: true, force: true });
    createVenv(python);
    const recoveredVenvPython = getVenvPython();
    run(recoveredVenvPython, ["-m", "ensurepip", "--upgrade"]);
    if (!tryCommand(recoveredVenvPython, ["-m", "pip", "--version"])) {
      throw new Error("Unable to bootstrap pip in backend build virtual environment.");
    }
    return;
  }

  if (!tryCommand(venvPython, ["-m", "pip", "--version"])) {
    console.log("pip still unavailable after ensurepip. Recreating backend build virtual environment...");
    fs.rmSync(venvDir, { recursive: true, force: true });
    createVenv(python);
    const recoveredVenvPython = getVenvPython();
    run(recoveredVenvPython, ["-m", "ensurepip", "--upgrade"]);
    if (!tryCommand(recoveredVenvPython, ["-m", "pip", "--version"])) {
      throw new Error("Unable to bootstrap pip in backend build virtual environment.");
    }
  }
}

function installDependenciesWithRecovery(venvPython, python) {
  console.log("Installing backend build dependencies...");
  try {
    ensurePipAvailable(venvPython, python);
    run(venvPython, ["-m", "pip", "install", "--upgrade", "pip", "setuptools", "wheel"]);
    run(venvPython, ["-m", "pip", "install", "-r", requirementsPath]);
    run(venvPython, [
      "-m",
      "pip",
      "install",
      "--force-reinstall",
      "--no-cache-dir",
      "pyinstaller",
      "pyinstaller-hooks-contrib"
    ]);
  } catch (error) {
    console.log("Dependency install failed. Attempting automatic virtual environment recovery...");
    cleanupBrokenPipArtifacts();
    fs.rmSync(venvDir, { recursive: true, force: true });
    createVenv(python);

    const recoveredVenvPython = getVenvPython();
    ensurePipAvailable(recoveredVenvPython, python);

    run(recoveredVenvPython, ["-m", "pip", "install", "--upgrade", "pip", "setuptools", "wheel"]);
    run(recoveredVenvPython, ["-m", "pip", "install", "-r", requirementsPath]);
    run(recoveredVenvPython, [
      "-m",
      "pip",
      "install",
      "--force-reinstall",
      "--no-cache-dir",
      "pyinstaller",
      "pyinstaller-hooks-contrib"
    ]);
  }
}

function main() {
  ensureDirectories();

  const python = resolvePythonCommand();
  // Always rebuild the backend virtual environment from scratch for deterministic,
  // clean EXE builds and to avoid stale/corrupted pip state between runs.
  if (fs.existsSync(venvDir)) {
    console.log("Recreating backend build virtual environment for a clean build...");
    fs.rmSync(venvDir, { recursive: true, force: true });
  }
  createVenv(python);

  const venvPython = getVenvPython();

  ensurePipAvailable(venvPython, python);

  installDependenciesWithRecovery(venvPython, python);

  console.log("Building bundled backend executable...");
  run(venvPython, [
    "-m",
    "PyInstaller",
    "--noconfirm",
    "--clean",
    "--onefile",
    "--name",
    "agentforge-backend",
    "--distpath",
    distDir,
    "--workpath",
    buildDir,
    "--specpath",
    specDir,
    "--hidden-import",
    "uvicorn.logging",
    "--hidden-import",
    "uvicorn.loops.auto",
    "--hidden-import",
    "uvicorn.protocols.http.auto",
    "--hidden-import",
    "uvicorn.protocols.websockets.auto",
    "--hidden-import",
    "uvicorn.lifespan.on",
    backendEntry
  ]);
}

main();
