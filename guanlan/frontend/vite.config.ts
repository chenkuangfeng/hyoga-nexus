import { defineConfig } from "vite";

export default defineConfig({
  server: { proxy: { "/api": "http://127.0.0.1:8710" } },
  build: {
    chunkSizeWarningLimit: 900,
    rollupOptions: {
      onwarn(warning, warn) {
        if (warning.code === "MODULE_LEVEL_DIRECTIVE") return;
        warn(warning);
      },
      output: {
        manualChunks: {
          react: ["react", "react-dom", "@tanstack/react-query"],
          antd: ["antd", "@ant-design/icons"],
          pro: ["@ant-design/pro-components"],
        },
      },
    },
  },
});
