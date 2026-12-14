/* Shapes of /lab-api/state (lab/controller/jobcluster.py and ledger.py, snapshot()). Optional fields may be null
   while a process is down or before the first refresh. */

export type WorkerView = {
  id: string;
  process_alive: boolean;
  pid: number | null;
  coordinator_alive: boolean | null;
  last_heartbeat_age_s: number | null;
  running: number | null;
  leases: number;
  deaths: number;
  done: number;
  hits: number;
  misses: number;
  hit_rate: number | null;
  busy_s: number | null;
  queue: number | null;
  heal_in_s: number | null;
};

export type KillRecord = {
  target: string;
  t_kill: number;
  method?: string;
  detect_s?: number | null;
  declared_dead_s?: number | null;
  first_lease_expiry_s?: number | null;
  first_relet_s?: number | null;
  last_relet_s?: number | null;
  orphaned_leases?: number;
  orphaned_queued_moved?: number;
  t_ready?: number;
  downtime_s?: number;
  replay_s?: number;
  replayed_records?: number;
  first_done_after_restart_s?: number;
};

export type JobView = {
  id: string;
  policy: string;
  label?: string | null;
  state: "running" | "finished";
  n_tasks: number;
  pending: number;
  leased: number;
  done: number;
  failed: number;
  progress: number;
  elapsed_s: number;
  created_at: number;
  finished_at: number | null;
  makespan_s: number | null;
  throughput_tasks_per_s: number | null;
  scene_hit_rate: number | null;
  lambda_busy: number | null;
  kills: KillRecord[] | null;
  worker_deaths: { worker: string; t: number; moved: number }[] | null;
  steal_events: number | null;
  stolen_tasks: number | null;
  queues: Record<string, number>;
  counters: Record<string, number | null>;
  series: [number, number][];
};

export type JobSummary = {
  id: string;
  policy: string;
  label?: string | null;
  n_tasks: number;
  done: number;
  failed: number;
  makespan_s: number | null;
  throughput: number | null;
  scene_hit_rate: number | null;
  lambda_busy: number | null;
  reissued_leases: number | null;
  duplicate_uploads: number | null;
  duplicate_conflicts: number | null;
  steal_events: number | null;
  worker_kills: number;
  coordinator_kills: number;
  finished_at: number | null;
};

export type ClusterView = {
  coordinator: {
    alive: boolean;
    pid: number | null;
    reachable: boolean;
    restart_in_s: number | null;
    uptime_s: number | null;
    lease_ttl_s: number;
    heartbeat_s: number;
    dead_after_s: number;
    sweep_s: number;
    boot: {
      replayed_records: number;
      torn_lines: number;
      replay_s: number;
      reconcile: { lost: number; found: number };
      t_ready: number | null;
      pid: number;
    } | null;
    wal: { records: number | null; bytes: number | null; fsync: string | null; fsyncs: number | null };
    generation: number;
    jobs_in_generation: number;
    restarts: number;
  };
  workers: WorkerView[];
  job: JobView | null;
  history: JobSummary[];
  /** The latest map scan (lab/controller/scan.py), shared by every viewer. */
  scan?: ScanSummary | null;
  leases: { key: string; worker: string; age_s: number; expires_in_s: number }[];
  busy: boolean;
  policies: string[];
  settings: {
    tasks: number;
    time_scale: number;
    workers: number;
    lease_ttl_s: number;
    heartbeat_s: number;
    sweep_s: number;
    heal_after_s: number;
    coord_restart_delay_s: number;
  };
};

export type ScanSummary = {
  job: string;
  bbox: [number, number, number, number];
  nx: number;
  ny: number;
  n_blocks: number;
  n_cells: number;
  created_at: number;
  fresh_blocks: number;
  state: string | null;
};

export type NodeView = {
  id: string;
  alive: boolean;
  pid: number | null;
  stale: boolean;
  role: "leader" | "follower" | "candidate" | "down" | null;
  term: number | null;
  leader: string | null;
  voted_for: string | null;
  commit_index: number | null;
  last_applied: number | null;
  log_length: number | null;
  chain_length: number | null;
  chain_head: string | null;
  epochs: number | null;
  heartbeat_age_ms: number | null;
  elections_started: number | null;
  peers: Record<string, { next_index: number; match_index: number; last_ack_ms_ago: number | null }> | null;
  heal_in_s: number | null;
  tampered: boolean;
};

export type AuditView = {
  ok: boolean | null;
  duration_ms: number | null;
  tampered_replicas: string[];
  n_findings: number;
  findings: { replica: string; index?: number; kind: string; signature_ok?: boolean | null; fields_changed?: string[]; detail?: string }[];
  reference: { replica: string | null; entries_checked: number | null; chain_length: number | null; chain_ok: boolean | null; accepted: number | null };
  replicas: Record<string, { reachable: boolean; commit_index: number | null; first_divergence: number | null; disk_matches_memory: boolean | null; memory_chain_ok: boolean | null }>;
  at: number;
};

export type LedgerView = {
  nodes: NodeView[];
  leader: string | null;
  term: number | null;
  alive: number;
  quorum: number;
  has_quorum: boolean;
  heads: { replicas: number; distinct_heads: number; all_equal: boolean; conflict: boolean };
  generation: number;
  launcher_alive: boolean;
  tamper: { node: string; index: number; at: number; reset_at: number; reset_in_s: number; old: string | null; new: string | null } | null;
  last_failover: { old: string; new: string; old_term: number; term: number; ms: number; at: number; measured_by: string } | null;
  pending_failover: boolean;
  last_audit: AuditView | null;
  writes: { batches: number; accepted: number; refused: number; failed: number };
  busy: boolean;
  settings: { heal_after_s: number; majority_heal_after_s: number; write_max: number; max_entries: number; tamper_reset_after_s: number; timing: Record<string, number> | null };
};

export type Snapshot = {
  now: number;
  cluster: ClusterView;
  ledger: LedgerView;
  guards: { destructive_cooldown_s: number; write_cooldown_s: number; reset_available_in_s: number; resetting: boolean };
  viewers: number;
};

export type LabEvent = { id: number; t: number; src: "cluster" | "ledger" | "lab"; type: string; [k: string]: unknown };

export type Entry = {
  seq: number;
  raft_index: number;
  raft_term: number;
  kind: string;
  party: string;
  epoch: number;
  model_id: string | null;
  prev_hash: string;
  entry_hash: string;
};

/** GET /lab-api/cluster/tasks: per-task state of the active (or latest) job, in the order the grid draws it. */
export type GridWire = {
  job: string | null;
  state: "running" | "finished" | null;
  policy: string | null;
  workers: string[];
  n: number;
  keys: string[];
  s: string; // one char per task: p pending, l leased, d done, f failed
  w: number[]; // worker index per task, -1 none
  r: number[]; // positions of re-issued tasks
  at: number;
};
