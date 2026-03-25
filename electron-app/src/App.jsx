import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  ActivityIcon,
  AgentLogoIcon,
  BookIcon,
  BlueprintIcon,
  BoltIcon,
  CodeIcon,
  ClockIcon,
  CloseIcon,
  DownloadIcon,
  FlowIcon,
  KeyIcon,
  LayersIcon,
  PackageIcon,
  SettingsIcon,
  ShieldCheckIcon,
  SparkIcon,
  StopIcon
} from "./components/Icons";

const PixelBlast = React.lazy(() => import("./components/PixelBlast"));

const bridge = window.agentForge || {
  backendBaseUrl: "http://127.0.0.1:8000",
  getBackendBaseUrl: async () => "http://127.0.0.1:8000",
  downloadArtifact: async (taskId) => window.open(`http://127.0.0.1:8000/api/download/${taskId}`, "_blank"),
  openExternal: async (url) => window.open(url, "_blank")
};

const MODE_OPTIONS = [
  { key: "simple", label: "Simple", framework: "tkinter", badge: "Fastest", blurb: "Focused utilities with the lightest packaging path and minimal dependency drag." },
  { key: "moderate", label: "Moderate", framework: "customtkinter", badge: "Balanced", blurb: "Cleaner desktop polish with CustomTkinter while staying practical to ship." },
  { key: "complex", label: "Complex", framework: "customtkinter", badge: "Premium", blurb: "The most refined CustomTkinter output with stronger UI depth and feature polish." }
];

const TERMINAL_STAGES = new Set(["done", "failed", "cancelled"]);
const BRAND_NAME = "AgentForge";
const PIPELINE_STAGES = [
  { key: "architecting", label: "Architect", Icon: BlueprintIcon },
  { key: "coding", label: "Coder", Icon: CodeIcon },
  { key: "testing", label: "Tester", Icon: ShieldCheckIcon },
  { key: "building", label: "Builder", Icon: BoltIcon },
  { key: "packaging", label: "Packager", Icon: PackageIcon }
];

const EMPTY_STATUS = {
  task_id: "",
  mode: "moderate",
  stage: "idle",
  active_stage: "queued",
  progress_percent: 0,
  progress_label: "Ready",
  logs: [],
  events: [],
  attempt: 0,
  provider_history: [],
  download_ready: false,
  error: null,
  download_name: null,
  cancel_requested: false
};

const EMPTY_SETTINGS = {
  provider_priority: ["gemini", "groq"],
  has_groq_key: false,
  has_gemini_key: false,
  groq_key_count: 0,
  gemini_key_count: 0,
  groq_key_preview: "",
  gemini_key_preview: "",
  groq_key_previews: [],
  gemini_key_previews: [],
  settings_path: ""
};

function parseKeyInput(value) {
  const values = [];
  const seen = new Set();
  value.replace(/\r/g, "\n").split("\n").forEach((line) => {
    line.split(",").map((item) => item.trim()).filter(Boolean).forEach((item) => {
      if (!seen.has(item)) {
        values.push(item);
        seen.add(item);
      }
    });
  });
  return values;
}

async function apiFetch(baseUrl, pathname, options = {}) {
  const response = await fetch(`${baseUrl}${pathname}`, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options
  });
  const text = await response.text();
  let payload = {};
  if (text) {
    try {
      payload = JSON.parse(text);
    } catch (error) {
      payload = { detail: text };
    }
  }
  if (!response.ok) {
    throw new Error(payload.detail || payload.error || "Request failed.");
  }
  return payload;
}

function stageTitle(stage) {
  switch (stage) {
    case "architecting":
      return "Architecting application structure";
    case "coding":
      return "Generating source files";
    case "testing":
      return "Running validation and self-tests";
    case "building":
      return "Preparing the build workspace";
    case "packaging":
      return "Packaging the Windows build";
    case "done":
      return "Build ready";
    case "failed":
      return "Forge failed";
    case "cancelled":
      return "Build cancelled";
    default:
      return "Awaiting build brief";
  }
}

function stageTone(stage) {
  if (stage === "done") return "success";
  if (stage === "failed") return "error";
  if (stage === "cancelled") return "warning";
  if (["architecting", "coding", "testing", "building", "packaging"].includes(stage)) return "active";
  return "idle";
}

function pipelineState(finalStage, activeStage, index) {
  const activeIndex = PIPELINE_STAGES.findIndex((item) => item.key === activeStage);
  if (finalStage === "done") return "complete";
  if (finalStage === "failed") {
    if (index < activeIndex) return "complete";
    if (index === Math.max(activeIndex, 0)) return "failed";
    return "pending";
  }
  if (finalStage === "cancelled") {
    if (index < activeIndex) return "complete";
    if (index === Math.max(activeIndex, 0)) return "cancelled";
    return "pending";
  }
  if (index < activeIndex) return "complete";
  if (index === activeIndex) return "active";
  return "pending";
}

function pipelineStateLabel(state) {
  if (state === "active") return "Working";
  if (state === "complete") return "Complete";
  if (state === "failed") return "Failed";
  if (state === "cancelled") return "Cancelled";
  return "Queued";
}

function MetricCard({ Icon, label, value, hint, tone = "default" }) {
  return (
    <article className={`metric-card metric-card--${tone}`}>
      <div className="metric-card__icon"><Icon size={18} /></div>
      <div className="metric-card__copy">
        <span>{label}</span>
        <strong>{value}</strong>
        {hint ? <small>{hint}</small> : null}
      </div>
    </article>
  );
}

export default function App() {
  const [backendBaseUrl, setBackendBaseUrl] = useState(bridge.backendBaseUrl || "");
  const [backendMeta, setBackendMeta] = useState({ supported_modes: ["simple", "moderate", "complex"], supported_app_types: ["cli", "tkinter", "customtkinter"] });
  const [settings, setSettings] = useState(EMPTY_SETTINGS);
  const [prompt, setPrompt] = useState("");
  const [selectedMode, setSelectedMode] = useState("moderate");
  const [taskId, setTaskId] = useState("");
  const [status, setStatus] = useState(EMPTY_STATUS);
  const [monitorOpen, setMonitorOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [geminiInput, setGeminiInput] = useState("");
  const [groqInput, setGroqInput] = useState("");
  const [infoMessage, setInfoMessage] = useState("");
  const [errorMessage, setErrorMessage] = useState("");
  const [isSavingKeys, setIsSavingKeys] = useState(false);
  const [isTestingKeys, setIsTestingKeys] = useState(false);
  const [isGenerating, setIsGenerating] = useState(false);
  const [isCancelling, setIsCancelling] = useState(false);
  const [typedBrand, setTypedBrand] = useState("");
  const [animatedProgress, setAnimatedProgress] = useState(0);
  const eventFeedRef = useRef(null);

  useEffect(() => {
    let index = 0;
    const timer = window.setInterval(() => {
      index += 1;
      setTypedBrand(BRAND_NAME.slice(0, index));
      if (index >= BRAND_NAME.length) window.clearInterval(timer);
    }, 110);
    return () => window.clearInterval(timer);
  }, []);

  useEffect(() => {
    let cancelled = false;
    async function resolveBackendBaseUrl() {
      if (backendBaseUrl) return;
      const resolvedUrl = await bridge.getBackendBaseUrl();
      if (!cancelled) setBackendBaseUrl(resolvedUrl);
    }
    void resolveBackendBaseUrl();
    return () => {
      cancelled = true;
    };
  }, [backendBaseUrl]);

  useEffect(() => {
    if (!backendBaseUrl) return undefined;
    let cancelled = false;
    async function bootstrap() {
      try {
        const [healthPayload, settingsPayload] = await Promise.all([
          apiFetch(backendBaseUrl, "/api/health"),
          apiFetch(backendBaseUrl, "/api/settings/api-keys")
        ]);
        if (!cancelled) {
          setBackendMeta({
            supported_modes: healthPayload.supported_modes || ["simple", "moderate", "complex"],
            supported_app_types: healthPayload.supported_app_types || ["cli", "tkinter", "customtkinter"]
          });
          setSettings(settingsPayload);
        }
      } catch (error) {
        if (!cancelled) setErrorMessage(String(error.message || error));
      }
    }
    void bootstrap();
    return () => {
      cancelled = true;
    };
  }, [backendBaseUrl]);

  useEffect(() => {
    if (!backendBaseUrl || !taskId) return undefined;
    let cancelled = false;
    async function pollStatus() {
      try {
        const payload = await apiFetch(backendBaseUrl, `/api/status/${taskId}`);
        if (cancelled) return;
        setStatus(payload);
        if (TERMINAL_STAGES.has(payload.stage)) {
          setIsGenerating(false);
          setIsCancelling(false);
          if (payload.stage === "done") setInfoMessage(`Forge complete. ${payload.download_name || "Build bundle"} is ready.`);
          else if (payload.stage === "cancelled") setInfoMessage("Build cancelled. The active forge job was stopped.");
          else setErrorMessage(payload.error || "The task failed.");
        } else {
          setIsGenerating(true);
        }
      } catch (error) {
        if (!cancelled) {
          setErrorMessage(String(error.message || error));
          setIsGenerating(false);
          setIsCancelling(false);
        }
      }
    }
    void pollStatus();
    const timer = setInterval(() => void pollStatus(), 1200);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [backendBaseUrl, taskId]);

  useEffect(() => {
    if (eventFeedRef.current) {
      eventFeedRef.current.scrollTop = eventFeedRef.current.scrollHeight;
    }
  }, [status.events]);

  useEffect(() => {
    const target = Math.max(0, Math.min(100, Math.round(status.progress_percent || 0)));
    if (animatedProgress === target) return undefined;
    const timer = window.setTimeout(() => {
      setAnimatedProgress((current) => current + Math.sign(target - current));
    }, 20);
    return () => window.clearTimeout(timer);
  }, [animatedProgress, status.progress_percent]);

  const selectedModeMeta = useMemo(() => MODE_OPTIONS.find((item) => item.key === selectedMode) || MODE_OPTIONS[1], [selectedMode]);
  const providerCount = (status.provider_history || []).length;
  const detailItems = useMemo(() => [
    { label: "Output Targets", value: (backendMeta.supported_app_types || []).join(", "), hint: "No web apps or multi-service stacks.", Icon: LayersIcon },
    { label: "Mode Routing", value: "Simple -> tkinter | Moderate/Complex -> customtkinter", hint: "Optimized for lighter packaging and cleaner UI output.", Icon: SparkIcon },
    { label: "Provider Chain", value: settings.provider_priority?.join(" -> ") || "gemini -> groq", hint: `${settings.gemini_key_count || 0} Gemini keys | ${settings.groq_key_count || 0} Groq keys`, Icon: FlowIcon }
  ], [backendMeta.supported_app_types, settings.provider_priority, settings.gemini_key_count, settings.groq_key_count]);
  const quickMetrics = useMemo(() => [
    { label: "Progress", value: `${status.progress_percent || 0}%`, hint: status.progress_label || "Ready", Icon: ActivityIcon, tone: stageTone(status.stage) },
    { label: "Current Stack", value: selectedModeMeta.framework, hint: `${selectedModeMeta.label} mode target`, Icon: LayersIcon },
    { label: "Attempts", value: String(status.attempt || 0), hint: "Validation repair loops", Icon: ClockIcon },
    { label: "Provider Calls", value: String(providerCount), hint: "Gemini-first routing trace", Icon: FlowIcon },
    { label: "Saved Keys", value: `${settings.gemini_key_count || 0} + ${settings.groq_key_count || 0}`, hint: "Gemini + Groq", Icon: KeyIcon },
    { label: "Download", value: status.download_ready ? "Ready" : "Pending", hint: status.download_name || "No build yet", Icon: DownloadIcon, tone: status.download_ready ? "success" : "default" }
  ], [providerCount, selectedModeMeta.framework, selectedModeMeta.label, settings.gemini_key_count, settings.groq_key_count, status.attempt, status.download_name, status.download_ready, status.progress_label, status.progress_percent, status.stage]);

  const canCloseMonitor = !isGenerating && TERMINAL_STAGES.has(status.stage);
  const canCancelTask = Boolean(taskId) && !TERMINAL_STAGES.has(status.stage) && !isCancelling;

  async function saveKeys() {
    if (!backendBaseUrl) return;
    const geminiKeys = parseKeyInput(geminiInput);
    const groqKeys = parseKeyInput(groqInput);
    if (!geminiKeys.length && !groqKeys.length) {
      setInfoMessage("Enter at least one API key to save. Use one key per line for fallback chains.");
      return;
    }
    setIsSavingKeys(true);
    setErrorMessage("");
    setInfoMessage("");
    try {
      const payload = {};
      if (geminiKeys.length) payload.gemini_api_keys = geminiKeys;
      if (groqKeys.length) payload.groq_api_keys = groqKeys;
      const response = await apiFetch(backendBaseUrl, "/api/settings/api-keys", { method: "POST", body: JSON.stringify(payload) });
      setSettings(response);
      setGeminiInput("");
      setGroqInput("");
      setInfoMessage("Provider keys saved locally. New jobs will snapshot this fallback chain.");
    } catch (error) {
      setErrorMessage(String(error.message || error));
    } finally {
      setIsSavingKeys(false);
    }
  }

  async function clearProvider(provider) {
    if (!backendBaseUrl) return;
    setErrorMessage("");
    setInfoMessage("");
    try {
      const response = await apiFetch(backendBaseUrl, `/api/settings/api-keys/${provider}`, {
        method: "DELETE"
      });
      setSettings(response);
      setInfoMessage(`${provider === "gemini" ? "Gemini" : "Groq"} fallback chain cleared.`);
    } catch (error) {
      setErrorMessage(String(error.message || error));
    }
  }

  async function removeProviderKey(provider, keyIndex) {
    if (!backendBaseUrl) return;
    setErrorMessage("");
    setInfoMessage("");
    try {
      const response = await apiFetch(backendBaseUrl, `/api/settings/api-keys/${provider}/${keyIndex}`, {
        method: "DELETE"
      });
      setSettings(response);
      setInfoMessage(`${provider === "gemini" ? "Gemini" : "Groq"} key removed from the saved chain.`);
    } catch (error) {
      setErrorMessage(String(error.message || error));
    }
  }

  async function testProviders() {
    if (!backendBaseUrl) return;
    setIsTestingKeys(true);
    setErrorMessage("");
    setInfoMessage("");
    try {
      const response = await apiFetch(backendBaseUrl, "/api/settings/test-llm", { method: "POST" });
      setInfoMessage(`Provider test succeeded via ${response.provider} (${response.model}).`);
    } catch (error) {
      setErrorMessage(String(error.message || error));
    } finally {
      setIsTestingKeys(false);
    }
  }

  async function forgeApplication() {
    if (!backendBaseUrl || !prompt.trim()) {
      setErrorMessage("Describe the application you want AgentForge to build.");
      return;
    }
    setIsGenerating(true);
    setIsCancelling(false);
    setMonitorOpen(true);
    setErrorMessage("");
    setInfoMessage("");
    setStatus({ ...EMPTY_STATUS, mode: selectedMode });
    try {
      const response = await apiFetch(backendBaseUrl, "/api/generate", { method: "POST", body: JSON.stringify({ prompt: prompt.trim(), mode: selectedMode }) });
      setTaskId(response.task_id);
      setInfoMessage("Forge job accepted. The live monitor is tracking the full pipeline.");
    } catch (error) {
      setIsGenerating(false);
      setErrorMessage(String(error.message || error));
    }
  }

  async function cancelGeneration() {
    if (!backendBaseUrl || !taskId || !canCancelTask) return;
    setIsCancelling(true);
    setErrorMessage("");
    setInfoMessage("");
    try {
      const response = await apiFetch(backendBaseUrl, `/api/cancel/${taskId}`, { method: "POST" });
      setStatus(response);
      setInfoMessage("Stop request sent. AgentForge is terminating the active build.");
    } catch (error) {
      setErrorMessage(String(error.message || error));
      setIsCancelling(false);
    }
  }

  async function downloadArtifact() {
    if (!taskId) return;
    await bridge.downloadArtifact(taskId);
  }

  function closeMonitor() {
    if (canCloseMonitor) setMonitorOpen(false);
  }

  return (
    <main className="app-shell">
      <div className="app-background" aria-hidden="true">
        <React.Suspense fallback={null}>
          <PixelBlast
            className="app-background__effect"
            variant="square"
            pixelSize={4}
            color="#B19EEF"
            patternScale={2}
            patternDensity={1}
            pixelSizeJitter={0}
            enableRipples
            rippleSpeed={0.4}
            rippleThickness={0.12}
            rippleIntensityScale={1.5}
            liquid={false}
            liquidStrength={0.12}
            liquidRadius={1.2}
            liquidWobbleSpeed={5}
            speed={0.5}
            edgeFade={0.25}
            transparent
            captureGlobalPointer
            style={{ position: "absolute", inset: 0 }}
          />
        </React.Suspense>
        <div className="app-background__veil" />
      </div>

      <div className="app-layout">
        <header className="topbar">
          <div className="brand">
            <div className="brand__mark"><AgentLogoIcon size={34} /></div>
            <div className="brand__copy">
              <h1 className="brand__title">
                <span>{typedBrand || "\u00A0"}</span>
                <span className="brand__cursor" aria-hidden="true" />
              </h1>
            </div>
          </div>
          <div className="topbar__actions">
            <button className="ghost-button" type="button" onClick={() => bridge.openExternal("https://ai.google.dev/gemini-api/docs")}>
              <BookIcon size={16} />
              <span>Docs</span>
            </button>
            <button className="ghost-button" type="button" onClick={() => setSettingsOpen(true)}>
              <SettingsIcon size={16} />
              <span>Provider Vault</span>
            </button>
          </div>
        </header>

        <section className="surface hero-card">
          <div className="hero-card__main">
            <p className="eyebrow">Guided Forge Studio</p>
            <h2>Describe the tool, pick a build mode, and monitor every agent until the Windows build lands.</h2>
            <p className="hero-copy">
              Simple mode now stays on <code>tkinter</code> for the quickest path. Moderate and complex modes target
              <code> customtkinter</code> for cleaner desktop polish without the heavier packaging cost of larger UI stacks.
            </p>
            <div className="hero-metrics">
              {detailItems.map((item) => (
                <MetricCard key={item.label} Icon={item.Icon} label={item.label} value={item.value} hint={item.hint} />
              ))}
            </div>
          </div>
          <aside className="hero-card__rail">
            <div className="readiness-card">
              <div className="readiness-card__header">
                <SparkIcon size={18} />
                <div>
                  <p className="eyebrow">System Readiness</p>
                  <h3>Current forge state</h3>
                </div>
              </div>
              <div className="readiness-list">
                <div className="readiness-row"><span>Backend</span><strong>{backendBaseUrl || "Resolving..."}</strong></div>
                <div className="readiness-row"><span>Current Mode</span><strong>{selectedModeMeta.label} / {selectedModeMeta.framework}</strong></div>
                <div className="readiness-row"><span>Gemini Keys</span><strong>{settings.gemini_key_count || 0}</strong></div>
                <div className="readiness-row"><span>Groq Keys</span><strong>{settings.groq_key_count || 0}</strong></div>
              </div>
            </div>
          </aside>
        </section>

        <section className="surface workspace">
          <div className="workspace__main">
            <div className="section-heading">
              <div>
                <p className="eyebrow">Build Brief</p>
                <h3>Project specification</h3>
              </div>
              <div className={`status-pill status-pill--${stageTone(status.stage)}`}>{stageTitle(status.stage)}</div>
            </div>
            <div className="mode-selector">
              {MODE_OPTIONS.filter((item) => (backendMeta.supported_modes || []).includes(item.key)).map((item) => (
                <button
                  key={item.key}
                  type="button"
                  className={`mode-chip ${selectedMode === item.key ? "mode-chip--active" : ""}`}
                  onClick={() => setSelectedMode(item.key)}
                >
                  <div className="mode-chip__header">
                    <strong>{item.label}</strong>
                    <span>{item.badge}</span>
                  </div>
                  <small>{item.framework}</small>
                  <p>{item.blurb}</p>
                </button>
              ))}
            </div>
            <div className="mode-banner">
              <div className="mode-banner__icon"><LayersIcon size={18} /></div>
              <div>
                <strong>{selectedModeMeta.label} mode targets {selectedModeMeta.framework}</strong>
                <span>{selectedModeMeta.blurb}</span>
              </div>
            </div>
            <label className="editor-label" htmlFor="forge-prompt">App brief</label>
            <textarea
              id="forge-prompt"
              className="forge-editor"
              value={prompt}
              onChange={(event) => setPrompt(event.target.value)}
              placeholder="Build a polished desktop calculator with expression history, keyboard shortcuts, copyable results, and a reliable self-test path that validates arithmetic operations before packaging."
            />
            <div className="forge-toolbar">
              <button className="primary-button primary-button--large" type="button" onClick={forgeApplication} disabled={isGenerating}>
                <SparkIcon size={16} />
                <span>{isGenerating ? "Forging..." : "Forge Application"}</span>
              </button>
              <div className="forge-toolbar__meta">
                <span>Last task</span>
                <strong>{taskId || "Not started yet"}</strong>
              </div>
              <div className="forge-toolbar__actions">
                {(taskId || monitorOpen) ? (
                  <button className="secondary-button" type="button" onClick={() => setMonitorOpen(true)}>
                    <ActivityIcon size={16} />
                    <span>Open Forge Monitor</span>
                  </button>
                ) : null}
                {status.download_ready ? (
                  <button className="secondary-button" type="button" onClick={downloadArtifact}>
                    <DownloadIcon size={16} />
                    <span>Download Build</span>
                  </button>
                ) : null}
              </div>
            </div>
            {infoMessage ? <div className="banner banner--info">{infoMessage}</div> : null}
            {errorMessage ? <div className="banner banner--error">{errorMessage}</div> : null}
          </div>

          <aside className="workspace__rail">
            <div className="rail-card">
              <div className="rail-card__header">
                <ActivityIcon size={18} />
                <div>
                  <p className="eyebrow">Live Snapshot</p>
                  <h3>Current build state</h3>
                </div>
              </div>
              <div className="metric-grid">
                {quickMetrics.map((item) => (
                  <MetricCard key={item.label} Icon={item.Icon} label={item.label} value={item.value} hint={item.hint} tone={item.tone} />
                ))}
              </div>
            </div>
          </aside>
        </section>
      </div>

      <aside className={`settings-drawer ${settingsOpen ? "settings-drawer--open" : ""}`}>
        <div className="settings-drawer__panel">
          <div className="settings-drawer__header">
            <div>
              <p className="eyebrow">Provider Vault</p>
              <h3>Fallback chain settings</h3>
            </div>
            <button className="window-action" type="button" onClick={() => setSettingsOpen(false)} aria-label="Close settings">
              <CloseIcon size={16} />
            </button>
          </div>
          <div className="settings-note">
            Gemini runs first. If each configured Gemini key fails, AgentForge automatically switches to Groq.
          </div>
          <div className="settings-block">
            <div className="settings-block__header">
              <div>
                <h4>Gemini key chain</h4>
                <small>{settings.has_gemini_key ? `${settings.gemini_key_count} saved` : "No keys saved yet"}</small>
              </div>
              <button className="text-button" type="button" onClick={() => clearProvider("gemini")} disabled={!settings.has_gemini_key}>Clear</button>
            </div>
            <textarea className="settings-textarea" value={geminiInput} onChange={(event) => setGeminiInput(event.target.value)} placeholder="Paste one Gemini API key per line" />
            <div className="key-preview-list">
              {(settings.gemini_key_previews || []).length ? settings.gemini_key_previews.map((item, index) => (
                <button
                  key={`gemini-${index}-${item}`}
                  type="button"
                  className="key-preview-pill"
                  onClick={() => removeProviderKey("gemini", index)}
                  title="Remove this key"
                >
                  <span>{item}</span>
                  <strong aria-hidden="true">x</strong>
                </button>
              )) : <span className="key-preview-pill key-preview-pill--empty">No Gemini keys stored</span>}
            </div>
          </div>
          <div className="settings-block">
            <div className="settings-block__header">
              <div>
                <h4>Groq fallback chain</h4>
                <small>{settings.has_groq_key ? `${settings.groq_key_count} saved` : "No keys saved yet"}</small>
              </div>
              <button className="text-button" type="button" onClick={() => clearProvider("groq")} disabled={!settings.has_groq_key}>Clear</button>
            </div>
            <textarea className="settings-textarea" value={groqInput} onChange={(event) => setGroqInput(event.target.value)} placeholder="Paste one Groq API key per line" />
            <div className="key-preview-list">
              {(settings.groq_key_previews || []).length ? settings.groq_key_previews.map((item, index) => (
                <button
                  key={`groq-${index}-${item}`}
                  type="button"
                  className="key-preview-pill"
                  onClick={() => removeProviderKey("groq", index)}
                  title="Remove this key"
                >
                  <span>{item}</span>
                  <strong aria-hidden="true">x</strong>
                </button>
              )) : <span className="key-preview-pill key-preview-pill--empty">No Groq keys stored</span>}
            </div>
          </div>
          <div className="settings-actions">
            <button className="primary-button" type="button" onClick={saveKeys} disabled={isSavingKeys}>
              <KeyIcon size={16} />
              <span>{isSavingKeys ? "Saving..." : "Save Keys"}</span>
            </button>
            <button className="secondary-button" type="button" onClick={testProviders} disabled={isTestingKeys}>
              <SparkIcon size={16} />
              <span>{isTestingKeys ? "Testing..." : "Test Providers"}</span>
            </button>
          </div>
          {settings.settings_path ? <p className="settings-path">Stored at {settings.settings_path}</p> : null}
        </div>
      </aside>

      {settingsOpen ? <button className="drawer-backdrop" type="button" aria-label="Close settings" onClick={() => setSettingsOpen(false)} /> : null}
      {monitorOpen ? (
        <section className="monitor-overlay" aria-modal="true" role="dialog">
          <div className="monitor-modal">
            <div className="monitor-modal__header">
              <div>
                <p className="eyebrow">Forge Monitor</p>
                <h3>{stageTitle(status.stage)}</h3>
                <p className="monitor-subtitle">{status.progress_label || "Preparing job state..."}</p>
              </div>
              <div className="monitor-header__actions">
                <span className={`status-pill status-pill--${stageTone(status.stage)}`}>{status.stage}</span>
                {canCancelTask ? (
                  <button className="window-action window-action--danger" type="button" onClick={cancelGeneration} disabled={isCancelling}>
                    <StopIcon size={14} />
                    <span>{isCancelling ? "Stopping..." : "Stop Build"}</span>
                  </button>
                ) : (
                  <button className="window-action" type="button" onClick={closeMonitor} disabled={!canCloseMonitor} aria-label="Close monitor">
                    <CloseIcon size={16} />
                  </button>
                )}
              </div>
            </div>
            <div className="monitor-overview">
              <section className="monitor-summary">
                <div className="monitor-summary__header">
                  <div>
                    <p className="eyebrow">Pipeline Summary</p>
                    <h4>{selectedModeMeta.label} mode / {selectedModeMeta.framework}</h4>
                  </div>
                  <div className={`progress-circle progress-circle--${stageTone(status.stage)}`} style={{ "--progress": animatedProgress }}>
                    <div className="progress-circle__inner">
                      <strong>{animatedProgress}%</strong>
                      <span>{status.progress_label || "Ready"}</span>
                    </div>
                  </div>
                </div>
                <div className="monitor-stage-strip">
                  {PIPELINE_STAGES.map((item, index) => {
                    const state = pipelineState(status.stage, status.active_stage, index);
                    const Icon = item.Icon;
                    return (
                      <article key={item.key} className={`stage-chip stage-chip--${state}`}>
                        <div className="stage-chip__icon"><Icon size={16} /></div>
                        <div className="stage-chip__copy">
                          <strong>{item.label}</strong>
                          <span>{pipelineStateLabel(state)}</span>
                        </div>
                      </article>
                    );
                  })}
                </div>
                <div className="monitor-core-stats">
                  <div className="monitor-core-stat">
                    <span>Task</span>
                    <strong>{taskId || "Pending"}</strong>
                  </div>
                  <div className="monitor-core-stat">
                    <span>Attempt</span>
                    <strong>{status.attempt || 0}</strong>
                  </div>
                  <div className="monitor-core-stat">
                    <span>Status</span>
                    <strong>{status.cancel_requested && !TERMINAL_STAGES.has(status.stage) ? "Stopping..." : status.progress_label || "Ready"}</strong>
                  </div>
                </div>
              </section>
            </div>

            <div className="monitor-grid">
              <section className="monitor-panel monitor-panel--activity">
                <div className="monitor-panel__header">
                  <div>
                    <p className="eyebrow">Agent Stream</p>
                    <h4>What the agents are doing</h4>
                  </div>
                  <div className="monitor-panel__actions">
                    {status.download_ready ? (
                      <button className="secondary-button" type="button" onClick={downloadArtifact}>
                        <DownloadIcon size={16} />
                        <span>Download Build</span>
                      </button>
                    ) : null}
                    {canCloseMonitor ? (
                      <button className="secondary-button" type="button" onClick={closeMonitor}>
                        <CloseIcon size={16} />
                        <span>Return to Studio</span>
                      </button>
                    ) : null}
                  </div>
                </div>
                <div className="event-feed" ref={eventFeedRef}>
                  {(status.events || []).length ? status.events.map((event, index) => (
                    <article key={`${event.timestamp}-${index}`} className={`event-card event-card--${event.level || "info"}`}>
                      <div className="event-card__meta">
                        <span>{event.display_time || event.timestamp}</span>
                        <strong>{event.agent}</strong>
                        <small>{event.stage}</small>
                      </div>
                      <h5>{event.message}</h5>
                      {event.detail ? <p>{event.detail}</p> : null}
                    </article>
                  )) : <div className="event-empty">The monitor will populate as soon as the orchestration begins.</div>}
                </div>
              </section>
            </div>
          </div>
        </section>
      ) : null}
    </main>
  );
}
