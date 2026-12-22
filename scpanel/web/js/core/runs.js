/* Runs: the rows of the backend's tables as objects, and finding one run by its key.
 *
 * A key is "<job name>:<uid>", because a name can be used again after its job is gone. */

import { state } from './data.js';
import { isNum } from './format.js';
import { learn } from './names.js';

const made = new WeakMap();

const TIMES = ['created', 'started', 'ended'];
/**
 * The rows of {fields: [...], rows: [[...]]} as objects, or its `runs` where it has them (see upToDate); made once per answer, so it
 * can be called in every render. The
 * platform's clock can be ahead of the one here: what is told to happen later than the answer itself happened just now, or a
 * run that has begun would be missing in every count of what runs now.
 */
export function rowsOf(answer) {
  if (!answer || !(answer.rows || answer.runs)) return [];
  if (answer.runs) return answer.runs;
  let list = made.get(answer);
  if (!list) {
    // A second less than that: its time is rounded.
    const f = answer.fields, last = answer.now ? answer.now - 1 : Infinity;
    list = answer.rows.map((r) => { const o = {}; for (let i = 0; i < f.length; i++) o[f[i]] = r[i]; for (const k of TIMES) if (o[k] > last) o[k] = last; return o; });
    made.set(answer, list);
    learn(answer.projects);
  }
  return list;
}

export const keyOf = (j) => j.key || j.name + ':' + (j.uid || Math.floor(j.created || 0));

let index = null, of = null;
/** The run with this key in the snapshot, or the newest one with this name when `key` is only a name. */
export function runByKey(key) {
  const s = state.snap;
  if (!s || !key) return null;
  if (of !== s) {
    of = s;
    index = new Map();
    for (const j of [...(s.jobs || []), ...(s.recent || [])]) {
      const k = keyOf(j);
      if (!index.has(k)) index.set(k, j);
      if (!index.has(j.name)) index.set(j.name, j);
    }
  }
  return index.get(key) || null;
}

/** The name to show; the job name when the display name is empty. */
export const titleOf = (j) => j.display_name || j.name;
/** A run of the snapshot says whose it is; one of the history names its person, or has no such field when all of them are mine. An empty name is nobody's. */
export const isMine = (r) => { const me = state.snap.config.user_name; return r.mine ?? (r.user === undefined || (!!me && r.user === me)); };
/** The end of a name that tells the nodes of a project apart, for places with little room: agent-node-s27 → s27. */
export const tailOf = (name) => {
  const last = String(name).split(/[-_]/).pop(), t = last.replace(/^[a-z]+(?=\d{4,}$)/i, '');   // of "ck11200" and "ck8000" the numbers tell them apart
  return last !== name && t.length <= 6 ? t : '';
};

/**
 * The ends of the names of one group, and what tells those with the same end apart: [{tail: 's4', head: 'gaia'}, …]. `head` is empty where
 * the end says enough. Of the pieces in which they differ the first one counts, and the next ones as long as two are still alike.
 */
export function tailsOf(names) {
  // Where the long numbers of a project go without their letters, the short ones do too: 800 beside 7600.
  const bare = new Set(names.map((n) => /^([a-z]+)\d{4,}$/i.exec(String(n).split(/[-_]/).pop())).filter(Boolean).map((m) => m[1]));
  const tails = names.map((n) => tailOf(n).replace(/^[a-z]+(?=\d+$)/i, (x) => bare.has(x) ? '' : x)), twins = new Map(), heads = new Map();
  tails.forEach((t, i) => { if (t) twins.set(t, (twins.get(t) || new Set()).add(names[i])); });
  for (const set of twins.values()) {
    if (set.size < 2) continue;
    const all = [...set].map((name) => [name, String(name).split(/[-_]/).slice(0, -1)]), own = all.map(([name, p]) => [name, p.filter((x) => !all.every(([, q]) => q.includes(x)))]);
    for (const [name, p] of own) {
      let k = 1;
      while (k < p.length && own.some(([other, q]) => other !== name && q.slice(0, k).join() === p.slice(0, k).join())) k++;
      heads.set(name, p.slice(0, k).join('-'));
    }
  }
  return names.map((name, i) => ({ tail: tails[i], head: heads.get(name) || '' }));
}

const WINDOWS = /Win/.test(navigator.platform || '');
/** A name or a path as one word of a command line, whatever is in it. */
export const quoted = (s) => WINDOWS ? `'${s.replace(/'/g, "''")}'` : /^[\w@%+=:,./~-]+$/.test(s) ? s : `'${s.replace(/'/g, `'\\''`)}'`;
/** A line for a terminal that calls sco as the panel does: the same program, which is seldom on the path, and the same profile. `found`: where the
 *  self-check found it, for as long as the backend has not said it. */
export function scoLine(what, found) {
  const { sco_command: own, sco_flags: flags } = (state.snap && state.snap.config) || {}, usual = WINDOWS ? '"$env:USERPROFILE\\.sco\\bin\\sco.exe"' : '~/.sco/bin/sco';
  return `${own || (WINDOWS ? '& ' : '') + (found ? quoted(found) : usual)} ${what}${flags || ''}`;
}
/** The command that stops a run, to be pasted into a terminal: the panel itself stops nothing. */
export const stopCommand = (job) => scoLine(`acp jobs stop --workspace-name=${quoted(state.snap.config.workspace)} ${quoted(job)}`);
/** The same for a container: the one that suspends it while it is open, else the one that starts it. */
export const containerCommand = (app, open) => scoLine(`cci apps ${open ? 'stop' : 'start'} ${quoted(app)} -w ${quoted(state.snap.config.workspace)}`);

/** When a run ended, from either form: snapshot jobs have completed and suspended, runs have ended. One that is over without the platform saying when
 *  ended when it was last heard of, as in /api/runs; it does not go on. */
export const endOf = (j) => j.ended ?? j.completed ?? j.suspended ?? (j.phase && !ACTIVE.has(j.phase) ? j.updated ?? j.started ?? j.created ?? null : null);
export const ACTIVE = new Set(['queued', 'starting', 'running', 'recovering', 'stopping']);
export const isActive = (j) => ACTIVE.has(j.phase);
// As every count of the backend has it: what is active and has started runs, whatever its phase is called, and the rest of it waits.
export const isRunning = (j) => isActive(j) && isNum(j.started);
export const isQueued = (j) => isActive(j) && !isNum(j.started);
/** Whether a run has a slice of a card: the history counts that as no card at all, on a cluster for slices. */
export const isSlice = (r) => !(r.gpus > 0) && (r.mig > 0 || /mig/i.test(r.cluster || ''));

/* ------------------------------------------------- the snapshot as an answer */

const FIELDS = ['key', 'name', 'display_name', 'project', 'user', 'cluster', 'quota', 'gpus', 'created', 'started', 'ended', 'phase', 'reclaimed'];
const HOUR = 3600, kept = new WeakMap();
/** What the snapshot knows, in the form of an answer about so many hours, for when the history cannot be read: the runs of now and those
 * that ended last. Its range begins with the first of these ends, because of the time before it nothing is known. */
export function present(snap, span, all) {
  const id = span + (all ? ' all' : ''), by = kept.get(snap) || {}, to = Math.floor(snap.generated_at), seen = new Set();
  if (!by[id]) {
    const list = [...(snap.jobs || []), ...(snap.recent || [])].filter((j) => (all || j.mine) && (isActive(j) || endOf(j) >= to - span * HOUR) && !seen.has(keyOf(j)) && seen.add(keyOf(j)));
    const from = list.reduce((t, j) => isActive(j) ? t : Math.min(t, endOf(j)), to - HOUR);
    by[id] = { fields: FIELDS, rows: list.map((j) => [keyOf(j), j.name, j.display_name, j.project, j.user, j.cluster, j.quota, j.gpus, j.created, j.started, isActive(j) ? null : endOf(j), j.phase, !!j.maybe_preempted && j.phase === 'failed']),
      waves: [], from, to, now: to, known: list.filter((j) => !isActive(j)).length };
    kept.set(snap, by);
  }
  return by[id];
}

const joined = new WeakMap();
/** An answer with the runs of now as the snapshot has them. One for several days is renewed only every few minutes, and what a page
 * counts as running and waiting has to be what the rest of the panel says. An end stays, whoever knew of it first. */
export function upToDate(a, snap) {
  let j = joined.get(a);
  if (!j || j.snap !== snap) {
    const now = present(snap, (a.to - a.from) / HOUR, a.scope === 'all'), runs = new Map(rowsOf(a).map((r) => [r.key, r]));
    for (const r of rowsOf(now)) if (!isNum(runs.get(r.key)?.ended)) runs.set(r.key, r);
    joined.set(a, j = { snap, answer: { ...a, to: Math.max(a.to, now.to), runs: [...runs.values()].sort((x, y) => (y.created ?? 0) - (x.created ?? 0)) } });
  }
  return j.answer;
}
