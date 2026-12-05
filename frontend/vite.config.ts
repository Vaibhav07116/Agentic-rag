import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig, type Plugin } from "vite";

/**
 * Inline the built CSS into index.html.
 *
 * The whole stylesheet is ~8 KB gzipped, and a render-blocking `<link>` adds a
 * full round trip before first paint on a throttled connection. Inlining trades
 * that request for ~10 KB of HTML; on a first visit it is a clear win, and the
 * HTML is not cached anyway. Font URLs still resolve because Vite emits them
 * under /assets.
 */
function inlineCss(): Plugin {
  return {
    name: "atlas-inline-css",
    apply: "build",
    enforce: "post",
    generateBundle(_options, bundle) {
      const html = Object.values(bundle).find(
        (item) => item.type === "asset" && item.fileName.endsWith(".html"),
      );
      if (!html || html.type !== "asset") return;

      let source = String(html.source);
      for (const item of Object.values(bundle)) {
        if (item.type !== "asset" || !item.fileName.endsWith(".css")) continue;
        const escaped = item.fileName.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
        const link = new RegExp(
          `<link[^>]*href="[^"]*${escaped}"[^>]*>`,
        );
        if (!link.test(source)) continue;
        source = source.replace(link, `<style>${String(item.source)}</style>`);
        delete bundle[item.fileName];
      }
      html.source = source;
    },
  };
}

export default defineConfig({
  plugins: [react(), tailwindcss(), inlineCss()],
  server: {
    port: 5173,
    // The OAuth start/callback endpoints are called on the app's own origin so
    // the HttpOnly state cookie is first-party. Everything else uses
    // VITE_API_URL directly.
    proxy: {
      "/api/integrations": {
        target: "http://localhost:8000",
        changeOrigin: false,
      },
    },
  },
  build: {
    rollupOptions: {
      output: {
        // Long-lived hashes let the browser cache React and Supabase across
        // deploys instead of re-downloading them with every app change.
        manualChunks(id: string) {
          if (!id.includes("node_modules")) return undefined;
          if (id.includes("@supabase")) return "supabase";
          if (id.includes("react")) return "react";
          return "vendor";
        },
      },
    },
  },
});
