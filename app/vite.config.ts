import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { VitePWA } from "vite-plugin-pwa";

// SWA serves the built frontend and fronts the Functions API at /api and auth
// at /.auth. Locally, `swa start` provides the same origin + an auth emulator.
export default defineConfig({
  plugins: [
    react(),
    VitePWA({
      registerType: "autoUpdate",
      includeAssets: ["favicon-32.png", "apple-touch-icon.png"],
      manifest: {
        name: "CoralCam",
        short_name: "CoralCam",
        description: "Motion events from your CoralCam.",
        id: "/",
        start_url: "/",
        scope: "/",
        display: "standalone",
        orientation: "portrait",
        background_color: "#05070B",
        theme_color: "#05070B",
        icons: [
          { src: "icon-192.png", sizes: "192x192", type: "image/png", purpose: "any" },
          { src: "icon-512.png", sizes: "512x512", type: "image/png", purpose: "any" },
          { src: "icon-512.png", sizes: "512x512", type: "image/png", purpose: "maskable" }
        ]
      },
      workbox: {
        // Precache the app shell (incl. bundled fonts + icons) so the PWA opens
        // offline to a shell. Event data and clips stay live-fetched: /api and
        // /.auth are excluded from the SPA navigation fallback and never cached.
        globPatterns: ["**/*.{js,css,html,woff,woff2,png,svg,ico}"],
        navigateFallback: "/index.html",
        navigateFallbackDenylist: [/^\/api/, /^\/\.auth/]
      }
    })
  ],
  build: {
    outDir: "dist"
  }
});
