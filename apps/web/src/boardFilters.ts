/**
 * Custom board filters: named sets of conditions ("Dangerous attacks, either
 * team, at least 10") that a live match must all meet to stay on the board.
 * Pure logic only, so it runs under `node --test` without the app.
 */

export type FieldKey =
  | "goals"
  | "minute"
  | "k"
  | "urg"
  | "d5"
  | "d10"
  | "fbar"
  | "xg"
  | "tslg"
  | "sot"
  | "soff"
  | "att"
  | "da"
  | "crn"
  | "pos"
  | "yc"
  | "rc";

/** Whose number a condition reads. Match-wide fields (Time, K·idx) ignore it. */
export type Who = "either" | "both" | "home" | "away" | "total" | "gap";
export type Op = "gte" | "lte";

export type Condition = { field: FieldKey; who: Who; op: Op; value: number };

export type FilterPreset = {
  id: string;
  name: string;
  on: boolean;
  conditions: Condition[];
};

type SideNumbers = { home: number | null; away: number | null };

/** What the filter needs from one board row, already read off the match. */
export type FilterRow = {
  minute: number;
  k: number;
  sides: Partial<Record<FieldKey, SideNumbers>>;
};

export const WHO_LABELS: Record<Who, string> = {
  either: "either team",
  both: "both teams",
  home: "home team",
  away: "away team",
  total: "both teams added up",
  gap: "difference between teams",
};

const PER_TEAM: Who[] = ["either", "both", "home", "away", "total", "gap"];

export const FIELDS: { key: FieldKey; label: string; column: string; who: Who[] | null }[] = [
  { key: "goals", label: "Goals", column: "Score", who: ["total", "gap", "either", "both", "home", "away"] },
  { key: "minute", label: "Minute", column: "Time", who: null },
  { key: "k", label: "K Index", column: "K·idx", who: null },
  { key: "urg", label: "Unrealised goals", column: "UrG", who: PER_TEAM },
  { key: "d5", label: "5-minute pressure", column: "Δ5′", who: PER_TEAM },
  { key: "d10", label: "Sustained pressure", column: "Δ10′", who: PER_TEAM },
  { key: "fbar", label: "Form Bar", column: "F Bar", who: PER_TEAM },
  { key: "xg", label: "Expected goals", column: "xG", who: PER_TEAM },
  { key: "tslg", label: "Minutes since last goal", column: "TSLG", who: ["either", "both", "home", "away"] },
  { key: "sot", label: "Shots on target", column: "SOT", who: PER_TEAM },
  { key: "soff", label: "Shots off target", column: "SOFF", who: PER_TEAM },
  { key: "att", label: "Attacks", column: "ATT", who: PER_TEAM },
  { key: "da", label: "Dangerous attacks", column: "DA", who: PER_TEAM },
  { key: "crn", label: "Corners", column: "CRN", who: PER_TEAM },
  { key: "pos", label: "Possession %", column: "POS", who: ["either", "both", "home", "away", "gap"] },
  { key: "yc", label: "Yellow cards", column: "YC", who: PER_TEAM },
  { key: "rc", label: "Red cards", column: "RC", who: PER_TEAM },
];

export function fieldInfo(key: FieldKey) {
  return FIELDS.find((f) => f.key === key) ?? FIELDS[0];
}

/** The "whose" choice that stays valid when the field changes. */
export function whoFor(field: FieldKey, current: Who): Who {
  const allowed = fieldInfo(field).who;
  if (!allowed) return current;
  return allowed.includes(current) ? current : allowed[0];
}

function passes(v: number | null | undefined, op: Op, target: number): boolean {
  if (v == null || !Number.isFinite(v)) return false;
  return op === "gte" ? v >= target : v <= target;
}

export function meetsCondition(row: FilterRow, c: Condition): boolean {
  if (!Number.isFinite(c.value)) return true;
  if (c.field === "minute") return passes(row.minute, c.op, c.value);
  if (c.field === "k") return passes(row.k, c.op, c.value);
  const s = row.sides[c.field];
  if (!s) return false;
  const { home, away } = s;
  switch (c.who) {
    case "home":
      return passes(home, c.op, c.value);
    case "away":
      return passes(away, c.op, c.value);
    case "both":
      return passes(home, c.op, c.value) && passes(away, c.op, c.value);
    case "total":
      return home != null && away != null && passes(home + away, c.op, c.value);
    case "gap":
      return home != null && away != null && passes(Math.abs(home - away), c.op, c.value);
    case "either":
    default:
      return passes(home, c.op, c.value) || passes(away, c.op, c.value);
  }
}

export function meetsPreset(row: FilterRow, preset: FilterPreset): boolean {
  return preset.conditions.every((c) => meetsCondition(row, c));
}

/** "Dangerous attacks · either team · at least 10" */
export function describeCondition(c: Condition): string {
  const f = fieldInfo(c.field);
  const op = c.op === "gte" ? "at least" : "at most";
  return f.who ? `${f.label} · ${WHO_LABELS[c.who]} · ${op} ${c.value}` : `${f.label} ${op} ${c.value}`;
}

export const PRESETS_KEY = "kalchas.boardFilters.v1";

const FIELD_KEYS = new Set<string>(FIELDS.map((f) => f.key));
const WHO_KEYS = new Set<string>(Object.keys(WHO_LABELS));

/** Reads saved presets, dropping anything an older or hand-edited copy got wrong. */
export function parsePresets(raw: string | null): FilterPreset[] {
  if (!raw) return [];
  let data: unknown;
  try {
    data = JSON.parse(raw);
  } catch {
    return [];
  }
  if (!Array.isArray(data)) return [];
  const out: FilterPreset[] = [];
  for (const p of data) {
    if (!p || typeof p !== "object") continue;
    const { id, name, on, conditions } = p as Record<string, unknown>;
    if (typeof id !== "string" || typeof name !== "string" || !Array.isArray(conditions)) continue;
    const conds: Condition[] = [];
    for (const c of conditions) {
      if (!c || typeof c !== "object") continue;
      const { field, who, op, value } = c as Record<string, unknown>;
      if (typeof field !== "string" || !FIELD_KEYS.has(field)) continue;
      if (typeof who !== "string" || !WHO_KEYS.has(who)) continue;
      if (op !== "gte" && op !== "lte") continue;
      if (typeof value !== "number" || !Number.isFinite(value)) continue;
      conds.push({ field: field as FieldKey, who: who as Who, op, value });
    }
    out.push({ id, name, on: on === true, conditions: conds });
  }
  return out;
}
