const { defineConfig } = require("vite");
const react = require("@vitejs/plugin-react").default;
const path = require("path");

module.exports = defineConfig({
  plugins: [react()],
  base: "./",
  build: {
    chunkSizeWarningLimit: 700
  },
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src")
    }
  },
  server: {
    port: 5173,
    host: "127.0.0.1"
  }
});
