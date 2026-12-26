import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";
import whytrace from "whytrace";

const api = process.env.API ?? "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [whytrace(), react()],
  server: { proxy: { "/api": api, "/__why": api } },
});
