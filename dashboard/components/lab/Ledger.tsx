"use client";

import { useEffect, useRef, useState } from "react";
import { CourseTag } from "@/components/CourseTag";
import { DetailsToggle } from "@/components/Details";
import { Btn, IconBtn, fmt } from "./bits";
import { LedgerTimeline } from "./LedgerTimeline";
import { API, type Act, type LedgerPoint, type Line, type Notice } from "./useLab";
import type { AuditView, Entry, LabEvent, LedgerView, NodeView, Snapshot } from "./types";

const WRITE_N = 10;

export function Ledger({
  snap,
  act,
  pending,
  notice,
  line,
  hist,
  log,
}: {
  snap: Snapshot | null;
  act: Act;
  pending: string | null;
  notice: Notice | null;
  line: Line | null;
  hist: LedgerPoint[];
  log: LabEvent[];
}) {
  const l = snap?.ledger ?? null;
  const cool = snap?.guards.destructive_cooldown_s ?? 0;
  const leader = l?.nodes.find((x) => x.id === l.leader) ?? null;
  const flagged = new Set(l?.last_audit && l.last_audit.ok === false ? l.last_audit.tampered_replicas : []);
  const status = statusLine(notice, line, l);
  const audit = l?.last_audit ?? null;
  const findings = audit && audit.ok === false ? audit.findings : [];
  const [open, setOpen] = useState(false);
  const t = l?.settings.timing;

  return (
    <section className="col col-ledger" aria-label="Replicated ledger">
      <div className="phead">
        <span className="lbl col-title">Ledger</span>
        <DetailsToggle open={open} onToggle={() => setOpen(!open)} />
        {l ? (
          <span className={`quorum ${l.has_quorum ? "ok" : "bad"}`} title={`Quorum is ${l.quorum} of ${l.nodes.length}`}>
            <b>
              {l.alive}/{l.nodes.length}
            </b>{" "}
            up{l.has_quorum ? "" : ", no quorum"}
            {l.term != null && (
              <>
                , term <b>{l.term}</b>
              </>
            )}
          </span>
        ) : (
          <span className="quorum sk-text" />
        )}
        <CourseTag course="ds" />
      </div>
      {open && (
        <div className="dtl-body">
          <p>
            Raft on 3 replicas: a follower that hears no heartbeat for {t ? `${t.election_min_ms} to ${t.election_max_ms}` : "300 to 600"} ms starts an
            election; a write commits once 2 of 3 replicas have it on disk, so one replica can die and nothing is lost.
          </p>
          <p>Every entry is Ed25519-signed and linked to the previous one by SHA-256; equal chain heads mean equal histories.</p>
          <p>Tamper edits a follower&apos;s disk but keeps the Raft index and term, which is all Raft compares, so Raft keeps committing. The audit compares content across replicas and names the edited one.</p>
        </div>
      )}

      <div className="replicas">
        {l
          ? l.nodes.map((nd) => <Replica key={nd.id} nd={nd} l={l} leader={leader} flagged={flagged.has(nd.id)} act={act} pending={pending} cool={cool} />)
          : [0, 1, 2].map((i) => <div key={i} className="rt sk-tile" />)}
      </div>

      <div className="lacts">
        <Btn kind="primary" busy={pending === "ledger:write"} disabled={!l || pending != null || (snap?.guards.write_cooldown_s ?? 0) > 0} onClick={() => act("ledger:write", "/ledger/write", { n: WRITE_N })} title="One signed protocol epoch: seal, commits, reveal">
          Write {WRITE_N} entries
        </Btn>
        <Btn kind="danger" busy={!!leader && pending === `ledger:kill:${leader.id}`} disabled={!leader || (l?.alive ?? 0) <= 1 || cool > 0 || pending != null} onClick={() => leader && act(`ledger:kill:${leader.id}`, `/ledger/nodes/${leader.id}/kill`)} title={leader ? `SIGKILL the leader ${leader.id}` : "No leader"}>
          Kill leader
        </Btn>
        <Btn kind="danger" busy={pending === "ledger:tamper"} disabled={!l || pending != null || !!l.tamper || !l.leader || cool > 0} onClick={() => act("ledger:tamper", "/ledger/tamper")} title="Edit one committed entry on a follower's disk, keeping its Raft index and term">
          Tamper follower
        </Btn>
        <Btn kind="ghost" busy={pending === "ledger:audit"} disabled={!l || pending != null} onClick={() => act("ledger:audit", "/ledger/audit")} title="Compare every replica's content, disk and memory, and replay the signatures">
          Audit
        </Btn>
      </div>

      <p className={`sline ${status.tone}`} role="status">
        {status.text}
      </p>

      {l && (
        <div className="lfacts">
          <span title="Signed entries committed through this page">
            accepted <b>{fmt.n(l.writes.accepted)}</b>
          </span>
          <span title="Requests refused by the state machine">
            refused <b>{l.writes.refused}</b>
          </span>
          <span title="No answer within the retry budget, for example without a quorum">
            not committed <b>{l.writes.failed}</b>
          </span>
          <span title="Last leader failover, kill to new leader">
            failover <b>{l.last_failover ? fmt.ms(l.last_failover.ms) : "n/a"}</b>
          </span>
          <span title="Last audit wall time">
            audit <b>{audit?.duration_ms != null ? fmt.ms(audit.duration_ms) : "n/a"}</b>
          </span>
        </div>
      )}

      {findings.length > 0 && <Findings audit={audit!} />}

      <LedgerTimeline hist={hist} log={log} ids={l?.nodes.map((x) => x.id) ?? ["n1", "n2", "n3"]} />

      <Chain chainLength={leader?.chain_length ?? null} generation={l?.generation ?? 0} ready={!!l} tamper={l?.tamper ?? null} show={findings.length ? 4 : 6} />
    </section>
  );
}

function statusLine(notice: Notice | null, line: Line | null, l: LedgerView | null): { text: string; tone: string } {
  if (notice && notice.key.startsWith("ledger") && !notice.ok && Date.now() - notice.at < 8000) return { text: notice.text, tone: "bad" };
  if (!l) return { text: "connecting", tone: "plain" };
  if (!l.has_quorum) return { text: `below quorum: ${l.alive} of ${l.nodes.length} up, writes refused`, tone: "bad" };
  if (l.pending_failover) return { text: "leader down, election running", tone: "warn" };
  const a = l.last_audit;
  if (line && a && a.ok === false && line.text.startsWith("audit")) {
    const f = a.findings.find((x) => x.index != null && /content|diverg/.test(x.kind)) ?? a.findings.find((x) => x.index != null) ?? a.findings[0];
    if (f) return { text: `audit: ${f.replica}${f.index != null ? ` entry ${f.index}` : ""} edited, ${f.kind.replace(/_/g, " ")}`, tone: "bad" };
  }
  if (line) return { text: line.text, tone: line.tone };
  if (l.leader) return { text: `leader ${l.leader}, term ${l.term}`, tone: "plain" };
  return { text: "electing a leader", tone: "warn" };
}

function Replica({ nd, l, leader, flagged, act, pending, cool }: { nd: NodeView; l: LedgerView; leader: NodeView | null; flagged: boolean; act: Act; pending: string | null; cool: number }) {
  const role = nd.alive ? nd.role ?? "starting" : "down";
  const isLeader = role === "leader";
  let mark: { t: string; cls: string; tip: string } | null = null;
  if (nd.alive && leader && !isLeader && nd.chain_head && leader.chain_head) {
    if (nd.chain_length === leader.chain_length) mark = nd.chain_head === leader.chain_head ? { t: "=", cls: "ok", tip: "Same chain head as the leader" } : { t: "≠", cls: "bad", tip: "Different chain head at the same length" };
    else mark = { t: `${(nd.chain_length ?? 0) - (leader.chain_length ?? 0)}`, cls: "warn", tip: "Entries behind the leader" };
  }
  const last = l.alive <= 1 && nd.alive;
  const tampered = l.tamper?.node === nd.id;
  return (
    <div className={`rt role-${role}${flagged ? " flag" : ""}`}>
      <div className="rt-top">
        <b className="mono">{nd.id}</b>
        <span className="role">{role}</span>
        <span className="rt-btns">
          {nd.alive ? (
            <IconBtn icon="kill" tone="bad" label={`Kill ${nd.id} (SIGKILL)`} busy={pending === `ledger:kill:${nd.id}`} disabled={last || cool > 0 || pending != null} onClick={() => act(`ledger:kill:${nd.id}`, `/ledger/nodes/${nd.id}/kill`)} />
          ) : (
            <IconBtn icon="start" label={`Start ${nd.id}`} busy={pending === `ledger:start:${nd.id}`} disabled={cool > 0 || pending != null} onClick={() => act(`ledger:start:${nd.id}`, `/ledger/nodes/${nd.id}/start`)} />
          )}
        </span>
      </div>
      <div className="rt-nums">
        <span>
          term <b>{nd.alive ? nd.term ?? "n/a" : "n/a"}</b>
        </span>
        <span>
          commit <b>{nd.alive ? fmt.n(nd.commit_index) : "n/a"}</b>
        </span>
      </div>
      <div className="rt-head" title={nd.chain_head ?? ""}>
        <span className="lbl">head</span>
        <code>{nd.alive ? fmt.hash(nd.chain_head) : "--------"}</code>
        {mark && (
          <span className={`hm ${mark.cls}`} title={mark.tip}>
            {mark.t}
          </span>
        )}
      </div>
      {(flagged || tampered || nd.heal_in_s != null) && (
        <div className="rt-flag">{flagged ? "flagged by audit" : tampered ? "disk edited" : `back in ${Math.ceil(nd.heal_in_s!)} s`}</div>
      )}
    </div>
  );
}

function Findings({ audit }: { audit: AuditView }) {
  return (
    <div className="findings">
      <span className="lbl">Audit findings</span>
      <table>
        <thead>
          <tr>
            <th>replica</th>
            <th className="num">entry</th>
            <th>finding</th>
            <th>signature</th>
            <th>field</th>
          </tr>
        </thead>
        <tbody>
          {audit.findings.slice(0, 3).map((f, i) => (
            <tr key={i}>
              <td className="mono bad">{f.replica}</td>
              <td className="num">{f.index ?? ""}</td>
              <td>{f.kind.replace(/_/g, " ")}</td>
              <td>{f.signature_ok == null ? "" : f.signature_ok ? "valid" : "invalid"}</td>
              <td className="mono" title={(f.fields_changed ?? []).join(", ")}>
                {(f.fields_changed ?? []).map((x) => x.split(".").pop()).join(", ")}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Chain({ chainLength, generation, ready, tamper, show }: { chainLength: number | null; generation: number; ready: boolean; tamper: LedgerView["tamper"]; show: number }) {
  const [rows, setRows] = useState<Entry[] | null>(null);
  const last = useRef<{ key: string; at: number }>({ key: "", at: 0 });
  useEffect(() => {
    const key = `${generation}:${chainLength}`;
    if (chainLength == null || key === last.current.key) return;
    const wait = Math.max(0, 2000 - (Date.now() - last.current.at));
    const h = setTimeout(() => {
      last.current = { key, at: Date.now() };
      fetch(`${API}/ledger/entries?limit=6`, { cache: "no-store" })
        .then((r) => (r.ok ? r.json() : null))
        .then((j) => j && setRows(j.entries as Entry[]))
        .catch(() => undefined);
    }, wait);
    return () => clearTimeout(h);
  }, [chainLength, generation]);
  return (
    <div className="chain">
      <div className="chain-head">
        <span className="lbl">Chain tail</span>
        {chainLength != null && <span className="lbl mono">length {fmt.n(chainLength)}</span>}
      </div>
      <table>
        <thead>
          <tr>
            <th className="num">seq</th>
            <th className="num">raft</th>
            <th>kind</th>
            <th>party</th>
            <th>entry hash</th>
          </tr>
        </thead>
        <tbody className={rows ? "reveal" : undefined}>
          {rows
            ? rows.slice(0, show).map((e) => (
                <tr key={e.seq} className={tamper && tamper.index === e.raft_index ? "hit" : undefined}>
                  <td className="num">{e.seq}</td>
                  <td className="num">
                    {e.raft_index}/{e.raft_term}
                  </td>
                  <td>{e.kind.replace(/_/g, " ")}</td>
                  <td className="mono">{e.party}</td>
                  <td className="mono">{fmt.hash(e.entry_hash)}</td>
                </tr>
              ))
            : Array.from({ length: ready ? 0 : 6 }, (_, i) => (
                <tr key={i}>
                  <td colSpan={5}>
                    <span className="sk sk-line" />
                  </td>
                </tr>
              ))}
          {rows && rows.length === 0 && (
            <tr>
              <td colSpan={5} className="muted">
                empty chain
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  );
}
