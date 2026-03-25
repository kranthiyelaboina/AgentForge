const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("agentForge", {
  backendBaseUrl: process.env.AGENTFORGE_BACKEND_URL || "",
  getBackendBaseUrl: () => ipcRenderer.invoke("get-backend-base-url"),
  downloadArtifact: (taskId) => ipcRenderer.invoke("download-artifact", taskId),
  openExternal: (url) => ipcRenderer.invoke("open-external", url)
});
