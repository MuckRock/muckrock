import { defineConfig } from "vite";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { svelte } from "@sveltejs/vite-plugin-svelte";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

export default defineConfig({
  base: process.env.VITE_ASSET_BASE || "/static/",
  build: {
    manifest: "manifest.json",
    outDir: path.resolve(__dirname, "muckrock/assets/dist"),
    rolldownOptions: {
      input: {
        main: path.resolve(__dirname, "muckrock/assets/entry.js"),
        foiamachine: path.resolve(__dirname, "muckrock/foiamachine/assets/entry.js"),
        docViewer: path.resolve(__dirname, "muckrock/assets/js/docViewer.js"),
        getHelp: path.resolve(__dirname, "muckrock/assets/js/getHelp.ts"),
        reviewAgency: path.resolve(__dirname, "muckrock/assets/js/reviewAgency.ts"),
        print: path.resolve(__dirname, "muckrock/assets/print.js"),
      },
    },
  },
  oxc: {
    // React 15 predates the automatic JSX runtime.
    jsx: {
      runtime: "classic",
      pragma: "React.createElement",
      pragmaFrag: "React.Fragment",
    },
  },
  plugins: [svelte()],
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "muckrock/assets"),
    },
    extensions: [".js", ".jsx", ".json", ".svelte", ".ts"],
    // Vitest otherwise resolves Svelte's server build, which can't mount components
    conditions: process.env.VITEST ? ["browser"] : undefined,
  },
  server: {
    port: 4200,
    host: true,
    cors: true,
    watch: {
      usePolling: true, // Important for Docker
      interval: 300,
      ignored: [
        "**/.git/**",
        "**/node_modules/**",
        "**/muckrock/static/**",
        "**/muckrock/assets/dist/**",
        "**/.venv/**",
        "**/__pycache__/**",
        "**/*.pyc",
      ],
    },
  },
  test: {
    include: ["muckrock/assets/js/**/*.test.{js,jsx}", "scripts/**/*.test.js"],
  },
});
