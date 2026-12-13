"use client";

import { useEffect, useRef, useState } from "react";
import { Badge, Btn, Concept, Fact, NoticeLine, fmt, type Tone } from "./bits";
import { API, type Act, type Notice } from "./useLab";
import type { AuditView, Entry, LedgerView, NodeView, Snapshot } from "./types";

const ROLE_TONE: Record<string, Tone> = { leader: "info", follower: "good", candidate: "warn", down: "bad" };

export function LedgerPanel({ snap, act, pending, notice }: { snap: Snapshot; act: Act; pending: string | null; notice: Notice | null }) {
  const l = snap.ledger;
  const cool = snap.guards.destructive_cooldown_s;
  const [n, setN] = useState(10);
  const flagged = new Set(l.last_audit && !l.last_audit.ok ? l.last_audit.tampered_replicas : []);
  const leaderNode = l.nodes.find((x) => x.id === l.leader) ?? null;
  const t = l.settings.timing;

  return (
    <section className="lab-section" aria-labelledby="ledger-h">
      <div className="lab-head">
        <h2 id="ledger-h">Replicated ledger: Raft, quorum, signed hash chain</h2>
        <p className="section-sub">
          Three replicas of the blind-protocol ledger from <code>distributed/ledger</code>, each its own process with its own log on disk. Raft orders and
          replicates Ed25519-signed requests; accepted entries form a SHA-256 hash chain; an auditor compares the replicas&apos; content. Election timeout{" "}
          {t ? `${t.election_min_ms} to ${t.election_max_ms} ms, heartbeat ${t.heartbeat_ms} ms` : "300 to 600 ms"}.
        </p>
      </div>

      <div className={`quorum ${l.has_quorum ? "ok" : "lost"}`} role="status">
        <b>
          {l.alive} of {l.nodes.length} replicas up, quorum is {l.quorum}.
        </b>{" "}
        {l.has_quorum
          ? l.leader
            ? `Leader ${l.leader} in term ${l.term}: writes commit once a majority has them on disk.`
            : "Electing a leader..."
          : "Below quorum: no leader can be elected and no write can commit. The survivors refuse instead of diverging."}
        {l.last_failover && (
          <span className="failover">
            {" "}
            Last failover: {l.last_failover.old} killed, {l.last_failover.new} elected in term {l.last_failover.term} after <b>{l.last_failover.ms.toFixed(0)} ms</b>.
          </span>
        )}
      </div>

      <div className="node-grid">
        {l.nodes.map((nd) => (
          <NodeCard key={nd.id} nd={nd} l={l} act={act} pending={pending} cool={cool} flagged={flagged.has(nd.id)} />
        ))}
      </div>

      <div className="grid lab-two">
        <div className="card">
          <h3>Write, tamper, audit</h3>
          <p className="sub">
            A batch is one protocol epoch: the ground-truth party seals, model owners commit prediction digests, the ground truth reveals. Every request is
            signed by the controller with that party&apos;s demo key and sent to the leader.
          </p>
          <div className="btn-row">
            <label className="num-in">
              entries
              <input type="number" min={1} max={l.settings.write_max} value={n} onChange={(e) => setN(Math.max(1, Math.min(l.settings.write_max, Number(e.target.value) || 1)))} />
            </label>
            <Btn kind="primary" busy={pending === "ledger:write"} disabled={pending != null || snap.guards.write_cooldown_s > 0} onClick={() => act("ledger:write", "/ledger/write", { n })}>
              Write {n} signed entries
            </Btn>
          </div>
          <div className="btn-row">
            <Btn kind="danger" busy={pending === "ledger:tamper"} disabled={pending != null || !!l.tamper || !l.leader || cool > 0} onClick={() => act("ledger:tamper", "/ledger/tamper")}
              title="Edit one committed entry on a follower's disk, keeping its Raft index and term">
              Tamper with a follower
            </Btn>
            <Btn busy={pending === "ledger:audit"} disabled={pending != null} onClick={() => act("ledger:audit", "/ledger/audit")}>
              Run audit
            </Btn>
          </div>
          <NoticeLine notice={notice} prefix="ledger" />
          <div className="facts">
            <Fact label="batches" value={l.writes.batches} />
            <Fact label="accepted" value={l.writes.accepted} />
            <Fact label="refused" value={l.writes.refused} />
            <Fact label="not committed" value={l.writes.failed} hint="no answer within the retry budget, for example without a quorum" />
          </div>
          {l.tamper && (
            <p className="tamper-note">
              <b>{l.tamper.node}</b>&apos;s copy of Raft entry {l.tamper.index} was edited on disk (prediction digest {fmt.hash(l.tamper.old, 8)}... became{" "}
              {fmt.hash(l.tamper.new, 8)}...). Its index and term are unchanged, so Raft keeps replicating. The ledger resets itself in{" "}
              {Math.ceil(l.tamper.reset_in_s)} s.
            </p>
          )}
        </div>
        <HeadsCard l={l} leader={leaderNode} />
      </div>

      <AuditCard audit={l.last_audit} />
      <Entries chainLength={leaderNode?.chain_length ?? null} generation={l.generation} />

      <div className="grid lab-two">
        <Concept title="Raft election and log replication">
          <p>
            Each replica waits a random election timeout. If no heartbeat (AppendEntries) arrives in time it becomes a <b>candidate</b>, increments the term and
            asks for votes; a replica grants one vote per term and only to a candidate whose log is at least as up to date as its own. The leader appends client
            requests to its log and sends them to the followers; an entry is <b>committed</b> once a majority has written it to disk, and only then applied and
            answered. Kill the leader to watch a new term begin.
          </p>
        </Concept>
        <Concept title="Quorum: why 2 of 3">
          <p>
            Any two majorities of three replicas share at least one replica, so a committed entry is always held by someone in the next majority, and a new
            leader must have it. With two replicas down the survivor cannot win an election or commit, so the ledger stops accepting writes instead of letting two
            sides diverge. It is crash fault tolerant for f = 1 with n = 2f + 1 = 3.
          </p>
        </Concept>
        <Concept title="Hash chain and signatures">
          <p>
            Every request is signed with Ed25519 by a party in the genesis registry; the leader and every replica verify it. Accepted entries are linked:
            each record&apos;s <code>prev_hash</code> is the previous record&apos;s SHA-256, starting from the genesis hash. Equal chain heads at the same length
            mean equal histories. Signatures stop forgery of another party&apos;s step; the chain makes reordering or editing visible.
          </p>
        </Concept>
        <Concept title="Crash faults vs Byzantine faults">
          <p>
            Raft tolerates crashes, not lies: its consistency check compares only (index, term), never content, so an operator who edits a replica&apos;s disk
            passes it forever (the tamper button shows this). The audit detects and attributes such edits by comparing content across replicas and replaying
            signatures, but it detects rather than prevents. Byzantine fault tolerance (for example PBFT) would need n = 3f + 1 = 4 replicas to mask one liar.
          </p>
        </Concept>
      </div>
    </section>
  );
}

function NodeCard({ nd, l, act, pending, cool, flagged }: { nd: NodeView; l: LedgerView; act: Act; pending: string | null; cool: number; flagged: boolean }) {
  const role = nd.alive ? nd.role ?? "starting" : "down";
  const tone = ROLE_TONE[role] ?? "plain";
  const last = l.alive <= 1 && nd.alive;
  return (
    <div className={`card node-card ${flagged ? "is-flagged" : ""} ${role === "leader" ? "is-leader" : ""} ${!nd.alive ? "is-bad" : ""}`}>
      <div className="card-top">
        <h3>{nd.id}</h3>
        <div className="badges">
          <Badge tone={tone}>{role}</Badge>
          {flagged && <Badge tone="bad">flagged by audit</Badge>}
        </div>
      </div>
      <div className="facts">
        <Fact label="term" value={nd.term ?? "n/a"} />
        <Fact label="commit index" value={nd.commit_index ?? "n/a"} />
        <Fact label="log length" value={nd.log_length ?? "n/a"} />
        <Fact label="chain length" value={nd.chain_length ?? "n/a"} />
        <Fact label="voted for" value={nd.voted_for ?? "none"} />
        <Fact label={role === "leader" ? "last follower ack" : "last AppendEntries"} value={nd.heartbeat_age_ms != null ? `${nd.heartbeat_age_ms} ms ago` : "n/a"} />
      </div>
      <div className="head-chip" title={nd.chain_head ?? ""}>
        head <code>{fmt.hash(nd.chain_head, 12)}</code>
      </div>
      {role === "leader" && nd.peers && (
        <p className="muted small">
          Followers matched up to:{" "}
          {Object.entries(nd.peers)
            .map(([p, v]) => `${p} ${v.match_index}`)
            .join(", ")}
        </p>
      )}
      {nd.heal_in_s != null && <p className="muted small">Auto-restart in {Math.ceil(nd.heal_in_s)} s if nobody starts it.</p>}
      <div className="btn-row">
        <Btn kind="danger" busy={pending === `ledger:kill:${nd.id}`} disabled={!nd.alive || last || cool > 0 || pending != null} onClick={() => act(`ledger:kill:${nd.id}`, `/ledger/nodes/${nd.id}/kill`)}>
          Kill{role === "leader" ? " leader" : ""}
        </Btn>
        {nd.alive ? (
          <Btn busy={pending === `ledger:restart:${nd.id}`} disabled={cool > 0 || pending != null} onClick={() => act(`ledger:restart:${nd.id}`, `/ledger/nodes/${nd.id}/restart`)}>
            Restart
          </Btn>
        ) : (
          <Btn kind="primary" busy={pending === `ledger:start:${nd.id}`} disabled={cool > 0 || pending != null} onClick={() => act(`ledger:start:${nd.id}`, `/ledger/nodes/${nd.id}/start`)}>
            Start
          </Btn>
        )}
      </div>
    </div>
  );
}

function HeadsCard({ l, leader }: { l: LedgerView; leader: NodeView | null }) {
  const live = l.nodes.filter((x) => x.alive && x.chain_head);
  const msg = !live.length
    ? "No replica is answering."
    : l.heads.all_equal
      ? `All ${live.length} running replicas hold the same chain: length ${live[0].chain_length}, head ${fmt.hash(live[0].chain_head, 12)}.`
      : l.heads.conflict
        ? "Two replicas hold different heads at the same length: their histories differ."
        : "Lengths differ: a replica is still catching up from the leader.";
  return (
    <div className="card">
      <h3>Chain head agreement</h3>
      <p className="sub">
        The head is the SHA-256 of the newest accepted entry, which covers every entry before it. Replicas that applied the same log hold the same head.
      </p>
      <p className={`heads ${l.heads.conflict ? "bad" : l.heads.all_equal ? "ok" : "warn"}`}>{msg}</p>
      <div className="table-scroll">
        <table>
          <thead>
            <tr>
              <th>replica</th>
              <th className="num">chain length</th>
              <th>head</th>
              <th>same as leader</th>
            </tr>
          </thead>
          <tbody>
            {l.nodes.map((nd) => {
              const same = leader && nd.alive && nd.chain_head && leader.chain_head && nd.chain_length === leader.chain_length ? nd.chain_head === leader.chain_head : null;
              return (
                <tr key={nd.id}>
                  <td>{nd.id}</td>
                  <td className="num">{nd.alive ? nd.chain_length ?? "n/a" : "down"}</td>
                  <td>
                    <code>{nd.alive ? fmt.hash(nd.chain_head, 16) : ""}</code>
                  </td>
                  <td>{same == null ? (nd.alive && leader && nd.id !== leader.id ? "catching up" : "") : same ? "yes" : "NO"}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p className="note">
        A replica whose disk was edited while it runs still holds the original entries in memory, so its head stays equal. That is why the audit also compares
        each replica&apos;s disk with its memory and with the other replicas.
      </p>
    </div>
  );
}

function AuditCard({ audit }: { audit: AuditView | null }) {
  if (!audit || audit.ok == null) {
    return (
      <div className="card">
        <h3>Cross-replica audit</h3>
        <p className="sub">No audit has run in this ledger yet. Press Run audit, or tamper with a follower (an audit runs right after).</p>
      </div>
    );
  }
  return (
    <div className={`card audit ${audit.ok ? "ok" : "bad"}`}>
      <h3>Cross-replica audit</h3>
      <p className="sub">
        Every replica reports the SHA-256 of each committed entry as stored on disk and as held in memory. For each index the copies are compared; the version
        held by most replicas (preferring one whose signature verifies) is the reference, and the reference log is replayed through a fresh state machine.
      </p>
      <p className={`audit-verdict ${audit.ok ? "ok" : "bad"}`} role="status">
        {audit.ok
          ? `No divergence. ${audit.reference.entries_checked ?? 0} entries checked, chain ${audit.reference.chain_ok ? "verifies" : "does NOT verify"}, in ${audit.duration_ms?.toFixed(0)} ms.`
          : `Tampering found on ${audit.tampered_replicas.join(", ") || "a replica"}: ${audit.n_findings} finding(s), ${audit.reference.entries_checked ?? 0} entries checked against reference ${audit.reference.replica}, in ${audit.duration_ms?.toFixed(0)} ms.`}
        <span className="muted"> Audited at {fmt.time(audit.at)}.</span>
      </p>
      {audit.findings.length > 0 && (
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th>replica</th>
                <th className="num">index</th>
                <th>finding</th>
                <th>signature of that copy</th>
                <th>field changed</th>
              </tr>
            </thead>
            <tbody>
              {audit.findings.map((f, i) => (
                <tr key={i} className="flag-row">
                  <td>
                    <b>{f.replica}</b>
                  </td>
                  <td className="num">{f.index ?? ""}</td>
                  <td>{f.kind.replace(/_/g, " ")}</td>
                  <td>{f.signature_ok == null ? "" : f.signature_ok ? "valid" : "invalid"}</td>
                  <td>
                    <code>{(f.fields_changed ?? []).join(", ")}</code>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className="table-scroll">
        <table>
          <thead>
            <tr>
              <th>replica</th>
              <th>reachable</th>
              <th className="num">commit index</th>
              <th className="num">first divergence</th>
              <th>disk = memory</th>
              <th>memory chain ok</th>
            </tr>
          </thead>
          <tbody>
            {Object.entries(audit.replicas).map(([rid, v]) => (
              <tr key={rid} className={audit.tampered_replicas.includes(rid) ? "flag-row" : undefined}>
                <td>{rid}</td>
                <td>{v.reachable ? "yes" : "no"}</td>
                <td className="num">{v.commit_index ?? ""}</td>
                <td className="num">{v.first_divergence ?? "none"}</td>
                <td>{v.disk_matches_memory == null ? "" : v.disk_matches_memory ? "yes" : "NO"}</td>
                <td>{v.memory_chain_ok == null ? "" : v.memory_chain_ok ? "yes" : "NO"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function Entries({ chainLength, generation }: { chainLength: number | null; generation: number }) {
  const [rows, setRows] = useState<Entry[] | null>(null);
  const last = useRef<{ key: string; at: number }>({ key: "", at: 0 });
  useEffect(() => {
    const key = `${generation}:${chainLength}`;
    if (chainLength == null || key === last.current.key) return;
    const wait = Math.max(0, 2000 - (Date.now() - last.current.at));
    const h = setTimeout(() => {
      last.current = { key, at: Date.now() };
      fetch(`${API}/ledger/entries?limit=10`, { cache: "no-store" })
        .then((r) => (r.ok ? r.json() : null))
        .then((j) => j && setRows(j.entries as Entry[]))
        .catch(() => undefined);
    }, wait);
    return () => clearTimeout(h);
  }, [chainLength, generation]);
  if (!rows || rows.length === 0) return null;
  return (
    <div className="card">
      <h3>Newest chain entries</h3>
      <p className="sub">As held by the leader. Each entry_hash covers the record and its prev_hash, so changing any earlier entry changes every later hash.</p>
      <div className="table-scroll">
        <table>
          <thead>
            <tr>
              <th className="num">seq</th>
              <th className="num">raft index / term</th>
              <th>kind</th>
              <th>party</th>
              <th className="num">epoch</th>
              <th>prev_hash</th>
              <th>entry_hash</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((e) => (
              <tr key={e.seq}>
                <td className="num">{e.seq}</td>
                <td className="num">
                  {e.raft_index} / {e.raft_term}
                </td>
                <td>
                  {e.kind.replace(/_/g, " ")}
                  {e.model_id ? <small> {e.model_id}</small> : null}
                </td>
                <td>{e.party}</td>
                <td className="num">{e.epoch}</td>
                <td>
                  <code>{fmt.hash(e.prev_hash, 10)}</code>
                </td>
                <td>
                  <code>{fmt.hash(e.entry_hash, 10)}</code>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
