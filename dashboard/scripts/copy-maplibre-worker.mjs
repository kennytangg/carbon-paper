// MapLibre GL 6 starts its web worker from a module file next to the library. Once bundled, the library cannot
// find that file, so the page serves the package's own worker from public/maplibre/ (same origin, CSP 'self')
// and points setWorkerUrl at it. Runs before every build and dev start, so the copy always matches the package.
import { copyFileSync, mkdirSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const pkg = join(root, "node_modules", "maplibre-gl");
const version = JSON.parse(readFileSync(join(pkg, "package.json"), "utf8")).version;
const out = join(root, "public", "maplibre");
mkdirSync(out, { recursive: true });
copyFileSync(join(pkg, "dist", "maplibre-gl-worker.mjs"), join(out, "maplibre-gl-worker.mjs"));
console.log(`maplibre-gl ${version} worker copied to public/maplibre/`);
