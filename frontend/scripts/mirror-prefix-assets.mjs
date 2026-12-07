// Mirror the assetPrefix'd build assets so the static export is servable from
// the domain root as well as from the /yuleOSH prefix.
//
// next.config.ts sets `assetPrefix: "/yuleOSH"`, so every HTML file references
// /yuleOSH/_next/*.css|js.  `next build` (output: "export") only writes
// out/_next, which means those URLs 404 when the site is served at the root —
// the page then renders unstyled.  Copy out/_next -> out/yuleOSH/_next so both
// /_next/* and /yuleOSH/_next/* resolve.
import { cpSync, existsSync, mkdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const outDir = join(dirname(fileURLToPath(import.meta.url)), "..", "out");
const prefix = "yuleOSH"; // keep in sync with assetPrefix in next.config.ts
const src = join(outDir, "_next");

if (!existsSync(src)) {
  console.warn("[mirror] out/_next not found; run `next build` first");
  process.exit(0);
}

const dest = join(outDir, prefix, "_next");
mkdirSync(dirname(dest), { recursive: true });
cpSync(src, dest, { recursive: true });
console.log(`[mirror] _next -> ${prefix}/_next`);
