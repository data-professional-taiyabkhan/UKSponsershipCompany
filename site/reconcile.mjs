/**
 * Pair a diff's "removed" rows with its "added" rows when they are the same
 * sponsor: a town change, a re-typed name, or a typo fix. Mirrors
 * snapshot/reconcile.py (same rules, same thresholds) so the site and the
 * Python reports give the same counts. See that file for the reasoning.
 */
const SUFFIXES = /\b(LIMITED|LTD|PLC|LLP|LLC|INC|CIC|CO|COMPANY|UK|THE)\b/g;
const TRADING_AS = /\b(T\/A|TRADING AS|T\/AS)\b.*$/;
const RENAME_THRESHOLD = 0.88;
const GENERIC_LEN = 8;

export function coreName(name) {
  let s = String(name).toUpperCase().replace(/&/g, " AND ");
  s = s.replace(TRADING_AS, " ");
  s = s.replace(/[^A-Z0-9 ]/g, " ");
  s = s.replace(SUFFIXES, " ");
  return s.replace(/\s+/g, " ").trim();
}

const town = (r) => String(r.town ?? "").replace(/\s+/g, " ").trim().toUpperCase();

/** Python difflib.SequenceMatcher(None, a, b).ratio(), same algorithm. */
export function similarity(a, b) {
  if (!a.length && !b.length) return 1;
  const b2j = new Map();
  for (let j = 0; j < b.length; j++) {
    if (!b2j.has(b[j])) b2j.set(b[j], []);
    b2j.get(b[j]).push(j);
  }
  // difflib's autojunk only applies to sequences of 200+ items; names are shorter.
  const longest = (alo, ahi, blo, bhi) => {
    let bi = alo, bj = blo, size = 0, j2len = new Map();
    for (let i = alo; i < ahi; i++) {
      const next = new Map();
      for (const j of b2j.get(a[i]) ?? []) {
        if (j < blo) continue;
        if (j >= bhi) break;
        const k = (j2len.get(j - 1) ?? 0) + 1;
        next.set(j, k);
        if (k > size) { bi = i - k + 1; bj = j - k + 1; size = k; }
      }
      j2len = next;
    }
    return [bi, bj, size];
  };
  let matches = 0;
  const queue = [[0, a.length, 0, b.length]];
  while (queue.length) {
    const [alo, ahi, blo, bhi] = queue.pop();
    const [i, j, k] = longest(alo, ahi, blo, bhi);
    if (k) {
      matches += k;
      if (alo < i && blo < j) queue.push([alo, i, blo, j]);
      if (i + k < ahi && j + k < bhi) queue.push([i + k, ahi, j + k, bhi]);
    }
  }
  return (2 * matches) / (a.length + b.length);
}

export function reconcile(diff) {
  const removed = diff.removed ?? [], added = diff.added ?? [];
  const usedA = new Set(), usedR = new Set(), pairs = [];
  const take = (i, j, kind, confidence) => {
    usedR.add(i); usedA.add(j);
    pairs.push({ kind, confidence, route: removed[i].route,
      before: { name: removed[i].name, town: removed[i].town },
      after: { name: added[j].name, town: added[j].town } });
  };

  const byCore = new Map();
  added.forEach((a, j) => {
    const k = `${a.route}|${coreName(a.name)}`;
    if (!byCore.has(k)) byCore.set(k, []);
    byCore.get(k).push(j);
  });
  removed.forEach((r, i) => {
    const core = coreName(r.name);
    if (!core) return;
    const cands = (byCore.get(`${r.route}|${core}`) ?? []).filter((j) => !usedA.has(j));
    if (!cands.length) return;
    const same = cands.filter((j) => town(added[j]) === town(r));
    if (same.length) take(i, same[0], "reworded", "high");
    else take(i, cands[0], "moved", core.length < GENERIC_LEN ? "medium" : "high");
  });

  removed.forEach((r, i) => {
    if (usedR.has(i)) return;
    const rc = coreName(r.name);
    let best = -1, bestS = 0;
    added.forEach((a, j) => {
      if (usedA.has(j) || a.route !== r.route || town(a) !== town(r)) return;
      const s = similarity(rc, coreName(a.name));
      if (s > bestS) { best = j; bestS = s; }
    });
    if (best >= 0 && bestS >= RENAME_THRESHOLD) take(i, best, "renamed", "medium");
  });

  return {
    pairs,
    removed: removed.filter((_, i) => !usedR.has(i)),
    added: added.filter((_, j) => !usedA.has(j)),
  };
}
