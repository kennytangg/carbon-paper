import type { BBox } from "./grid";

/* Shapes of POST /lab-api/scan and GET /lab-api/scan/{job}/cells (lab/controller/jobcluster.py) and of
   dashboard/data/plots.json (dashboard/scripts/export_plots.py). */

export type CellValues = {
  map_agb_Mg_ha: number | null;
  estimate_agb_Mg_ha: number | null;
  credit_agb_Mg_ha: number | null;
  estimate_tC_ha: number | null;
  credit_tCO2e_ha: number | null;
  canopy_height_m: number | null;
  gedi_agbd: number | null;
  features_missing: number | null;
};

export type BlockStatus = "pending" | "leased" | "done" | "store" | "failed";

export type BlockWire = {
  key: string;
  id: string;
  bbox: BBox;
  cells: string[];
  status?: BlockStatus;
  worker?: string | null;
  exec_s?: number | null;
  relet?: { from: string | null; to: string | null }[];
  dups?: number;
  failed_attempts?: number;
};

export type CellWire = { id: string; block: string; bbox: BBox; v?: CellValues | null };

export type KillWire = { target: string; t_kill: number; detect_s: number | null; first_relet_s: number | null; last_relet_s: number | null; orphaned_leases: number | null };

export type ScanWire = {
  ok: boolean;
  job: string;
  state: "running" | "finished" | "dropped";
  created_at: number;
  elapsed_s: number;
  makespan_s: number | null;
  finished_at: number | null;
  bbox: BBox;
  nx: number;
  ny: number;
  area_ha: number;
  n_cells: number;
  n_blocks: number;
  counts: Record<BlockStatus, number>;
  per_worker: Record<string, number>;
  counters: Record<string, number>;
  kills: KillWire[];
  blocks: BlockWire[];
  cells: CellWire[];
};

export type SubmitWire = {
  ok: boolean;
  job_id: string;
  fresh_cells: number;
  from_store_blocks: number;
  workers: string[];
  message: string;
  bbox: BBox;
  nx: number;
  ny: number;
  area_ha: number;
  n_cells: number;
  n_blocks: number;
  blocks: BlockWire[];
  cells: CellWire[];
};

export type ScanBlock = {
  key: string;
  id: string;
  bbox: BBox;
  cells: string[];
  status: BlockStatus;
  worker: string | null;
  exec_s: number | null;
  relet: { from: string | null; to: string | null }[];
  dups: number;
  eventAt: number; // client ms of the last live event that moved it
  flashAt: number; // client ms of the last requeue or re-issue (yellow flash)
};

/** The scan the page shows, mutated in place; React re-renders through a version counter. */
export type Scan = {
  job: string;
  state: "running" | "finished" | "dropped";
  createdAt: number;
  elapsed: number; // server seconds since the job was created, as of elapsedAt
  elapsedAt: number; // client ms when elapsed was received
  makespan: number | null;
  bbox: BBox;
  nx: number;
  ny: number;
  area: number;
  nCells: number;
  counters: Record<string, number>;
  kills: KillWire[];
  blocks: Map<string, ScanBlock>;
  byId: Map<string, string>; // block id -> key
  cells: CellWire[];
  loaded: boolean; // a /cells picture has arrived
};

export type PlotRow = {
  id: string;
  d: "HCSA" | "GEO-TREES" | "Labriere" | "Danum";
  r: string;
  ha: number | null;
  lat: number;
  lon: number;
  f: number;
  p: number;
  e: number;
  held_out?: boolean;
  est?: number;
  ee?: number;
  cr?: number;
};

export type PlotsFile = {
  plots: PlotRow[];
  counts: Record<string, number>;
  prediction: string;
  model: { mu: number; q: number; n_train: number; n_features: number; carbon_fraction: number; co2_per_c: number; method: string };
};
