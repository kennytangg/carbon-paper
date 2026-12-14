/* The scan grid, as lab/controller/scan.py defines it: global, aligned cells of 0.0009 degrees, blocks of 2 x 2
   cells, a box snapped to whole blocks (each side to the nearest block edge, at least one block). The page only
   previews; the controller snaps again and decides. */

export const CELL = 0.0009;
export const BLOCK = 0.0018;
export const MIN_CELLS = 2;
export const MAX_CELLS = 10;
/** Indo-Malaya (west, south, east, north): the realm the bias correction mu is calibrated for. */
export const REALM: [number, number, number, number] = [94, -11.5, 141.5, 7.5];

export type BBox = [number, number, number, number];
export type Snap = { bbox: BBox; nx: number; ny: number; cells: number; problem: null | "too_big" | "outside_realm" };

const r6 = (x: number) => Math.round(x * 1e6) / 1e6;

function edges(lo: number, hi: number): [number, number] {
  let a = Math.round(lo / BLOCK);
  let b = Math.round(hi / BLOCK);
  if (b <= a) {
    a = Math.floor((lo + hi) / 2 / BLOCK + 1e-9);
    b = a + 1;
  }
  return [a, b];
}

/** Snap a dragged box (any corner order) to whole blocks. */
export function snapBox(x0: number, y0: number, x1: number, y1: number): Snap {
  const w = Math.min(x0, x1);
  const e = Math.max(x0, x1);
  const s = Math.min(y0, y1);
  const n = Math.max(y0, y1);
  const [bw, be] = edges(w, Math.max(e, w + 1e-9));
  const [bs, bn] = edges(s, Math.max(n, s + 1e-9));
  const nx = (be - bw) * 2;
  const ny = (bn - bs) * 2;
  const bbox: BBox = [r6(bw * BLOCK), r6(bs * BLOCK), r6(be * BLOCK), r6(bn * BLOCK)];
  let problem: Snap["problem"] = null;
  if (nx > MAX_CELLS || ny > MAX_CELLS) problem = "too_big";
  else if (bbox[0] < REALM[0] || bbox[2] > REALM[2] || bbox[1] < REALM[1] || bbox[3] > REALM[3]) problem = "outside_realm";
  return { bbox, nx, ny, cells: nx * ny, problem };
}

/** Area of a lon/lat box on the sphere, in hectares (same formula as the controller). */
export function areaHa([w, s, e, n]: BBox): number {
  const R = 6371008.8;
  const rad = Math.PI / 180;
  return (R * R * (e - w) * rad * Math.abs(Math.sin(n * rad) - Math.sin(s * rad))) / 10000;
}

export function ring([w, s, e, n]: BBox): [number, number][] {
  return [
    [w, s],
    [e, s],
    [e, n],
    [w, n],
    [w, s],
  ];
}

/** Block grid lines over a view (for the draw mode), or null when the view is too wide to draw them. */
export function blockLines(w: number, s: number, e: number, n: number, maxLines = 220): [number, number][][] | null {
  const i0 = Math.floor(w / BLOCK);
  const i1 = Math.ceil(e / BLOCK);
  const j0 = Math.floor(s / BLOCK);
  const j1 = Math.ceil(n / BLOCK);
  if (i1 - i0 + (j1 - j0) > maxLines) return null;
  const out: [number, number][][] = [];
  for (let i = i0; i <= i1; i++) out.push([
    [r6(i * BLOCK), s],
    [r6(i * BLOCK), n],
  ]);
  for (let j = j0; j <= j1; j++) out.push([
    [w, r6(j * BLOCK)],
    [e, r6(j * BLOCK)],
  ]);
  return out;
}
