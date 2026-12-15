import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type MouseEvent,
  type ReactElement,
} from "react";
import {
  HoverLedger,
  HoverTip,
  hoverBarPct,
  hoverLead,
  windowLabel,
  windowRecipe,
  type HoverScale,
  type WindowBlock,
} from "./HoverTip";
import {
  FirstHalfTag,
  PickBox,
  PickTag,
  liveCards,
  SpyglassIcon,
  WatchlistButton,
  isLook,
  usePick,
} from "./WatchlistPicks";
import { logVisitEvent, visitorId } from "./visit";
import { MatchOverlay, type OverlayMatch } from "./MatchPanel";
import { ComebackTag, type ComebackMark } from "./ComebackTag";
import { SiteFooter } from "./ContactForm";
import { GoalAlertToggle } from "./GoalAlertToggle";
import { TelegramIcon, ThemeToggle } from "./ThemeToggle";
import { useGoalAlerts } from "./goalAlerts";
import kalchasMark from "./assets/kalchas-mark.png";
import { BrandIdentity } from "./BrandHero";
import { CustomFilterChips, CustomFilterEditor, presetSummary } from "./CustomFilters";
import {
  PRESETS_KEY,
  meetsPreset,
  parsePresets,
  type Condition,
  type FieldKey,
  type FilterPreset,
  type FilterRow,
} from "./boardFilters";

const TELEGRAM_FREE_JOIN_URL = "https://t.me/Kalchas_Tips_Free";

type SideValue = { home: number; away: number };
/** `value` is null when there is no reading (Form Bar without enough recent games). */
type TeamCell = {
  value: number | null;
  triggered?: boolean;
  note?: string | null;
  delivered?: boolean;
};
type StrategyBlock = {
  teams: { home?: TeamCell; away?: TeamCell };
  threshold?: number;
  match?: number | null;
  /** K block only: chance (0-100) of a goal by either team in the next 20'. */
  goal_soon?: number | null;
};

type OddsLine = {
  home?: number;
  draw?: number;
  away?: number;
};

type OddsFlat = OddsLine & {
  matched?: number;
  kickoff?: OddsLine | null;
  live?: OddsLine | null;
};

type LastGoal = {
  minute?: number;
  side?: string;
  team?: string;
};

type MatchEvent = {
  event_type: "goal" | "card" | string;
  minute: number;
  side: string;
  team?: string | null;
  player_name?: string | null;
  detail?: string | null;
};

export type LiveMatch = {
  match_id: string;
  home_team: string;
  away_team: string;
  minute: number;
  score: string;
  league?: string | null;
  status_short?: string | null;
  minute_display?: string | null;
  country_code?: string | null;
  country_name?: string | null;
  country_logo?: string | null;
  home_team_id?: number | null;
  away_team_id?: number | null;
  home_team_logo?: string | null;
  away_team_logo?: string | null;
  hot_score?: number;
  stat_lines?: Record<string, SideValue>;
  /** "box" when xG used shot locations; "shots" when it is the rougher on/off-target guess. */
  xg_source?: string | null;
  strategy_status?: Record<string, StrategyBlock>;
  active_strategies?: string[];
  odds?: OddsFlat | null;
  last_goal?: LastGoal | null;
  goal_events?: { minute: number; side: string }[];
  card_events?: MatchEvent[];
  /** Explicit override from the feed. When omitted, activity counters decide. */
  statless?: boolean;
  last_5min?: WindowBlock | null;
  last_10min?: WindowBlock | null;
  /** Comeback alert on this match: the ↺ tag on the trailing favourite. */
  comeback?: ComebackMark | null;
  /** Live price of one more goal (Over goals + 0.5; by half-time in the 1st half),
   * without the bookmaker's margin: what the sweet spot compares. */
  next_goal_price?: number | null;
  /** The same Over price as the bookmaker quotes it. */
  next_goal_book_price?: number | null;
  /** How often our alerts landed in this league over the last `days` days;
   * only sent for a league with stars (3 from 80%, 4 from 90%, 5 from 95%). */
  league_rating?: LeagueRating | null;
};

type LeagueRating = {
  stars: number;
  landed: number;
  settled: number;
  matches: number;
  pct: number;
  days: number;
};

type RecentAlert = {
  id: number;
  match_id: string;
  strategy: string;
  team?: string | null;
  value: number;
  minute: number;
  score?: string | null;
  home_team?: string | null;
  away_team?: string | null;
  state?: string;
  kind?: string | null;
  scoring_side?: string | null;
  goal_minute?: number | null;
  opponent_side?: string | null;
  delivery_status?: string;
  created_at: string;
  /** When the scanner settled it as a goal; only on a confirmed signal. */
  confirmed_at?: string | null;
  current_score?: string | null;
  current_minute?: number | null;
  current_status?: string | null;
  kickoff_home?: number | null;
  kickoff_away?: number | null;
};
type SweetSpot = {
  ht1_start: number;
  ht1_end: number;
  ht2_start: number;
  ht2_end: number;
  include_injury_time: boolean;
  /** One more goal must pay at least this; 0 = clock windows only. */
  min_next_goal_price: number;
};
type PresenceCountry = { code: string; count: number };
type Presence = { count: number; countries: PresenceCountry[] };
type LiveResponse = {
  matches: LiveMatch[];
  source: string;
  recent_alerts?: RecentAlert[];
  sweet_spot?: SweetSpot;
  board?: { xg_margin?: number };
  presence?: Presence;
};
type FeedStatus = {
  state: string;
  mode: string;
  connected: boolean;
  last_message_at?: string | null;
  last_http_poll_at?: string | null;
  updated_at?: string | null;
};
type SortKey =
  | "league"
  | "score"
  | "match"
  | "minute"
  | "odds"
  | "kscore"
  | "rule_of_three"
  | "delta_5min"
  | "pressure_index"
  | "delta_goal"
  | "tslg"
  | "shots_on_target"
  | "shots_off_target"
  | "xg"
  | "attacks"
  | "dangerous_attacks"
  | "corners"
  | "possession";
type SortDir = "asc" | "desc";

const POLL_MS = 15_000;
const FAV_KEY = "kalchas.favorites.v1";
const SHORT_KO = 1.68;
const DEFAULT_SWEET_SPOT: SweetSpot = {
  ht1_start: 28,
  ht1_end: 44,
  ht2_start: 72,
  ht2_end: 88,
  include_injury_time: false,
  min_next_goal_price: 1.84,
};
const TSLG_COOLDOWN = 10;
const GOAL_HOLD_MS = 10000;

type GoalSide = "home" | "away" | "both";
type GoalFlash = {
  matchId: string;
  side: GoalSide;
  fromHome: number;
  fromAway: number;
  until: number;
};
const FINISHED_STATUS = new Set([
  "FT",
  "AET",
  "PEN",
  "PST",
  "CANC",
  "ABD",
  "SUSP",
  "AWD",
  "WO",
  "W/O",
]);

/** Feed wording shown to end users. Provider and billing detail stays server-side. */
const FEED_COPY: Record<string, { label: string; title: string; body: string }> = {
  live: {
    label: "Live",
    title: "Live coverage active",
    body: "Match data is updating as play develops.",
  },
  idle: {
    label: "Idle",
    title: "No supported matches are live right now",
    body: "Coverage appears automatically when the next match kicks off.",
  },
  paused: {
    label: "Paused",
    title: "Live coverage is temporarily paused",
    body: "Match data will return shortly.",
  },
  starting: {
    label: "Starting",
    title: "Connecting to live coverage",
    body: "The match feed is starting up.",
  },
  unconfigured: {
    label: "Offline",
    title: "Live coverage is not configured",
    body: "This dashboard is running without a match feed.",
  },
};

const STRATEGY_CARD: Record<string, string> = {
  rule_of_three: "Unrealised Goals",
  delta_5min: "Δ5′",
  pressure_index: "Δ10′",
  delta_goal: "Form Bar",
  npei: "ΦI",
  kscore: "K Index",
};

const SIGNAL_TONE: Record<string, string> = {
  Monitoring: "monitoring",
  Confirmed: "confirmed",
  Expired: "expired",
};

const KIND_RANK: Record<string, number> = {
  confirmed: 0,
  monitoring: 1,
  counter_scored: 2,
  too_late: 3,
  half_ended: 4,
  no_goal: 5,
};

const XG_HINT =
  "What a team's shots were worth, by where they were taken: a penalty counts 0.76, a shot in the box 0.12, one from outside 0.035. A ~ means the league sends no shot locations, so every shot counts 0.08: a rougher guess.";

const XG_ROUGH_NOTE = "Rough guess: this league sends no shot locations.";

const STRAT_COLS: {
  key: string;
  label: string;
  name: string;
  digits: number;
  tip: string;
  suffix?: string;
  signed?: boolean;
  tone: string;
  scale: HoverScale;
}[] = [
  {
    key: "rule_of_three",
    label: "UrG",
    name: "Unrealised goals",
    digits: 1,
    tone: "urg",
    scale: { min: -1, max: 3 },
    tip: "Shots say they should have scored more. Around 1 is worth a look. Negative means the score is already ahead of the chances.",
  },
  {
    key: "delta_5min",
    label: "Δ5′",
    name: "5-minute pressure",
    digits: 1,
    tone: "d5",
    scale: { min: 0, max: 12 },
    tip: "Pressure in the last 5 minutes. 4 is common. 8+ is a real wave.",
  },
  {
    key: "pressure_index",
    label: "Δ10′",
    name: "Sustained pressure",
    digits: 0,
    tone: "d10",
    scale: { min: 0, max: 100 },
    tip: "Shots in the last 10 minutes, 10 points each, plus 1 point per 5% possession. Same as InPlayScanner's PI1. 70 is a surge.",
  },
  {
    key: "delta_goal",
    label: "F Bar",
    name: "Form Bar",
    digits: 1,
    tone: "lbar",
    scale: { min: -2, max: 2 },
    tip: "Goals behind the pace their form sets: their median scored and the opponent's median conceded over the last 10 games, spread over 90 minutes. 1.0 is a goal behind. Ahead means they have scored more than their pace so far. Done means they already have their full expected share. Needs 5+ recent games, or reads blank.",
  },
  {
    key: "xg",
    label: "xG",
    name: "Expected goals",
    digits: 2,
    tone: "xg",
    scale: { min: 0, max: 3 },
    tip: XG_HINT,
  },
];

const K_SCALE: HoverScale = { min: 0, max: 100 };
/** Shade reference for the goal-soon % in the K column: 44+ full ink, fading below. */
const GOAL_SOON_BAR = 55;

const STAT_COLS: { key: string; label: string }[] = [
  { key: "shots_on_target", label: "SOT" },
  { key: "shots_off_target", label: "SOFF" },
  { key: "attacks", label: "ATT" },
  { key: "dangerous_attacks", label: "DA" },
  { key: "corners", label: "CRN" },
  { key: "possession", label: "POS" },
  { key: "yellow_cards", label: "YC" },
  { key: "red_cards", label: "RC" },
];

function isShortKo(price?: number | null): boolean {
  return typeof price === "number" && Number.isFinite(price) && price > 1 && price < SHORT_KO;
}

/** How far the longer price steps back. 1.40 to 1.68 is the normal step. */
function otherPriceStep(home?: number | null, away?: number | null): "" | "step-39" | "step-48" | "step-83" {
  if (!isShortKo(home) && !isShortKo(away)) return "";
  if (typeof home !== "number" || typeof away !== "number") return "";
  if (!Number.isFinite(home) || !Number.isFinite(away) || home <= 1 || away <= 1 || home === away) {
    return "";
  }
  const fav = Math.min(home, away);
  if (fav < 1.25) return "step-83";
  if (fav < 1.4) return "step-48";
  return "step-39";
}

function sideStepClass(side: "home" | "away", home?: number | null, away?: number | null): string {
  const step = otherPriceStep(home, away);
  if (!step) return "";
  const favouriteIsHome = (home as number) < (away as number);
  const sideIsFavourite = side === "home" ? favouriteIsHome : !favouriteIsHome;
  return sideIsFavourite ? "" : ` is-${step}`;
}

type BoardSide = "home" | "away";

function statLineValue(match: LiveMatch, key: string, side: BoardSide): number | null {
  const value = match.stat_lines?.[key]?.[side];
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function cardTotal(match: LiveMatch, side: BoardSide): number {
  return (statLineValue(match, "yellow_cards", side) ?? 0) + (statLineValue(match, "red_cards", side) ?? 0);
}

/** Longer price leading possession, shots on target, and corners together. */
function underdogRun(match: LiveMatch): {
  side: BoardSide;
  price: number;
  possession: readonly [number, number];
  shots: readonly [number, number];
  corners: readonly [number, number];
  favouriteHasMoreCards: boolean;
} | null {
  const ko = kickoffHomeAway(match.odds);
  if (typeof ko.home !== "number" || typeof ko.away !== "number") return null;
  if (ko.home === ko.away || ko.home <= 1 || ko.away <= 1) return null;
  if (!isShortKo(ko.home) && !isShortKo(ko.away)) return null;
  const side: BoardSide = ko.home < ko.away ? "away" : "home";
  const favourite: BoardSide = side === "home" ? "away" : "home";
  const pair = (key: string): readonly [number, number] | null => {
    const dog = statLineValue(match, key, side);
    const fav = statLineValue(match, key, favourite);
    if (dog == null || fav == null) return null;
    return [dog, fav];
  };
  const possession = pair("possession");
  const shots = pair("shots_on_target");
  const corners = pair("corners");
  if (!possession || !shots || !corners) return null;
  if (possession[0] < possession[1] + 8) return null;
  if (shots[0] < shots[1] + 2) return null;
  if (corners[0] < corners[1] + 2) return null;
  const price = side === "home" ? ko.home : ko.away;
  return {
    side,
    price,
    possession,
    shots,
    corners,
    favouriteHasMoreCards: cardTotal(match, favourite) > cardTotal(match, side),
  };
}

function kickoffHomeAway(odds?: OddsFlat | null): { home?: number; away?: number } {
  if (!odds) return {};
  const nested = odds.kickoff;
  const line =
    nested && (nested.home != null || nested.away != null) ? nested : odds;
  return { home: line.home, away: line.away };
}

function fmtCell(v: number | undefined | null, digits = 1): string {
  if (v === undefined || v === null || Number.isNaN(v)) return "—";
  return Number.isInteger(v) && digits === 0
    ? String(v)
    : Number(v).toFixed(digits);
}

function fmtStrat(
  v: number | undefined | null,
  digits: number,
  extras?: { suffix?: string; signed?: boolean },
): string {
  if (v === undefined || v === null || Number.isNaN(v)) return "—";
  const core =
    extras?.signed && v > 0
      ? `+${fmtCell(v, digits)}`
      : fmtCell(v, digits);
  return extras?.suffix && core !== "—" ? `${core}${extras.suffix}` : core;
}

function fmtAlertValue(alert: RecentAlert): string {
  if (alert.strategy === "kscore" || alert.strategy === "pressure_index") {
    return fmtStrat(alert.value, 0);
  }
  return fmtStrat(alert.value, 1);
}

function agoText(iso?: string | null): string {
  const ago = minutesAgo(iso);
  if (ago == null || ago < 1) return "";
  return `${ago}′ ago`;
}

function flagEmoji(cc?: string | null): string {
  if (!cc || cc.length !== 2) return "";
  const base = 0x1f1e6;
  return String.fromCodePoint(
    ...[...cc.toUpperCase()].map((c) => base + c.charCodeAt(0) - 65),
  );
}

function flagCdnUrl(cc?: string | null): string {
  if (!cc || cc.length !== 2) return "";
  return `https://flagcdn.com/20x15/${cc.toLowerCase()}.png`;
}

function apifootballBadgeUrl(
  teamId?: number | null,
  teamName?: string,
): string {
  if (!teamId || teamId <= 0 || !teamName) return "";
  let slug = teamName
    .toLowerCase()
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "");
  while (/^[a-z]\.\s*/.test(slug)) {
    slug = slug.replace(/^[a-z]\.\s*/, "");
  }
  slug = slug
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/-+/g, "-")
    .replace(/^-+|-+$/g, "");
  if (!slug) return "";
  return `https://apiv3.apifootball.com/badges/${teamId}_${slug}.jpg`;
}

function loadFavorites(): Set<string> {
  try {
    const raw = localStorage.getItem(FAV_KEY);
    const arr = raw ? (JSON.parse(raw) as string[]) : [];
    return new Set(arr);
  } catch {
    return new Set();
  }
}

function saveFavorites(ids: Set<string>) {
  localStorage.setItem(FAV_KEY, JSON.stringify([...ids]));
}

function liveUrl(visitor: string, matchId: string | null, referrer: string): string {
  if (!visitor) return "/api/live";
  const params = new URLSearchParams({ vid: visitor });
  if (matchId) params.set("m", matchId);
  if (referrer) params.set("ref", referrer);
  return `/api/live?${params.toString()}`;
}

function logJoinClick(visitor: string) {
  logVisitEvent("tg_free", visitor);
}

export function countryFlag(code: string): string {
  const letters = code.trim().toUpperCase();
  // "" (no CF-IPCountry) and "XX"/"T1" (Cloudflare's unknown/Tor markers)
  // aren't real ISO codes -- regional-indicator math on them prints garbage.
  if (!/^[A-Z]{2}$/.test(letters) || letters === "XX") return "";
  const points = [...letters].map((char) => 127397 + char.charCodeAt(0));
  return String.fromCodePoint(...points);
}

/** The K column: the match's chance of a goal in the next 20', which the board sorts by. */
function matchK(m: LiveMatch): number {
  const k = m.strategy_status?.kscore;
  const soon = Number(k?.goal_soon);
  if (k?.goal_soon != null && Number.isFinite(soon)) return soon;
  const home = Number(k?.teams?.home?.value);
  const away = Number(k?.teams?.away?.value);
  const hotter = Math.max(
    Number.isFinite(home) ? home : 0,
    Number.isFinite(away) ? away : 0,
  );
  if (hotter > 0) return hotter;
  const combined = Number(k?.match ?? m.hot_score ?? 0);
  return Number.isFinite(combined) ? combined : 0;
}

function parseScore(score: string): [number, number] {
  const [h, a] = String(score || "")
    .split("-")
    .map((x) => Number(x.trim()));
  return [Number.isFinite(h) ? h : 0, Number.isFinite(a) ? a : 0];
}

function scoreTotal(m: LiveMatch): number {
  const [h, a] = parseScore(m.score);
  return h + a;
}

function detectGoalFlash(
  prev: string | undefined,
  next: string,
): Omit<GoalFlash, "matchId" | "until"> | null {
  if (prev == null || prev === next) return null;
  const [fromHome, fromAway] = parseScore(prev);
  const [home, away] = parseScore(next);
  const homeUp = home > fromHome;
  const awayUp = away > fromAway;
  if (!homeUp && !awayUp) return null;
  return {
    side: homeUp && awayUp ? "both" : homeUp ? "home" : "away",
    fromHome,
    fromAway,
  };
}

function tslgMinutes(match: LiveMatch): {
  home: number | null;
  away: number | null;
} {
  let homeGoal: number | null = null;
  let awayGoal: number | null = null;
  for (const g of match.goal_events || []) {
    if (g.side === "home") homeGoal = g.minute;
    if (g.side === "away") awayGoal = g.minute;
  }
  if (match.last_goal?.minute != null) {
    if (match.last_goal.side === "home") homeGoal = match.last_goal.minute;
    if (match.last_goal.side === "away") awayGoal = match.last_goal.minute;
  }
  return {
    home: homeGoal != null ? Math.max(0, match.minute - homeGoal) : null,
    away: awayGoal != null ? Math.max(0, match.minute - awayGoal) : null,
  };
}

function minTslg(match: LiveMatch): number {
  const t = tslgMinutes(match);
  const vals = [t.home, t.away].filter((v): v is number => v != null);
  if (!vals.length) return Number.POSITIVE_INFINITY;
  return Math.min(...vals);
}

function stratMax(m: LiveMatch, key: string): number {
  const b = m.strategy_status?.[key];
  return Math.max(b?.teams?.home?.value ?? 0, b?.teams?.away?.value ?? 0);
}

function statMax(m: LiveMatch, key: string): number {
  const s = m.stat_lines?.[key];
  return Math.max(s?.home ?? 0, s?.away ?? 0);
}

/** Shots, attacks, corners. Possession 50/50 and cards do not count as stats. */
const ACTIVITY_STAT_KEYS = [
  "shots_on_target",
  "shots_off_target",
  "attacks",
  "dangerous_attacks",
  "corners",
] as const;

function isMatchStatless(m: LiveMatch): boolean {
  if (m.statless === true) return true;
  if (m.statless === false) return false;
  const lines = m.stat_lines || {};
  return !ACTIVITY_STAT_KEYS.some((key) => {
    const line = lines[key];
    return Number(line?.home || 0) > 0 || Number(line?.away || 0) > 0;
  });
}

/** Per-team columns a custom filter can read, and where each one lives on the match. */
const FILTER_STRAT_KEYS: [FieldKey, string][] = [
  ["urg", "rule_of_three"],
  ["d5", "delta_5min"],
  ["d10", "pressure_index"],
  ["fbar", "delta_goal"],
];
const FILTER_STAT_KEYS: [FieldKey, string][] = [
  ["xg", "xg"],
  ["sot", "shots_on_target"],
  ["soff", "shots_off_target"],
  ["att", "attacks"],
  ["da", "dangerous_attacks"],
  ["crn", "corners"],
  ["pos", "possession"],
  ["yc", "yellow_cards"],
  ["rc", "red_cards"],
];

function finiteOrNull(v: unknown): number | null {
  if (v == null) return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
}

/** The numbers a custom filter reads from one match, as the board shows them. */
function filterRow(m: LiveMatch): FilterRow {
  const [home, away] = parseScore(m.score);
  const sides: FilterRow["sides"] = { goals: { home, away } };
  for (const [field, key] of FILTER_STRAT_KEYS) {
    const teams = m.strategy_status?.[key]?.teams;
    sides[field] = { home: finiteOrNull(teams?.home?.value), away: finiteOrNull(teams?.away?.value) };
  }
  for (const [field, key] of FILTER_STAT_KEYS) {
    const line = m.stat_lines?.[key];
    sides[field] = { home: finiteOrNull(line?.home), away: finiteOrNull(line?.away) };
  }
  // A team that has not scored yet has gone the whole match without a goal.
  const t = tslgMinutes(m);
  sides.tslg = { home: t.home ?? m.minute, away: t.away ?? m.minute };
  return { minute: m.minute, k: matchK(m), sides };
}

function compareMatches(
  a: LiveMatch,
  b: LiveMatch,
  key: SortKey,
  dir: SortDir,
): number {
  let cmp = 0;
  switch (key) {
    case "league":
      cmp = String(a.league || "").localeCompare(String(b.league || ""));
      break;
    case "score":
      cmp = scoreTotal(a) - scoreTotal(b);
      break;
    case "match":
      cmp = a.home_team.localeCompare(b.home_team);
      break;
    case "minute":
      cmp = a.minute - b.minute;
      break;
    case "odds":
      cmp = (a.odds?.home ?? 99) - (b.odds?.home ?? 99);
      break;
    case "kscore":
      cmp = matchK(a) - matchK(b);
      break;
    case "tslg": {
      const am = minTslg(a);
      const bm = minTslg(b);
      const ax = Number.isFinite(am) ? am : 999;
      const bx = Number.isFinite(bm) ? bm : 999;
      cmp = ax - bx;
      break;
    }
    case "rule_of_three":
    case "delta_5min":
    case "pressure_index":
    case "delta_goal":
      cmp = stratMax(a, key) - stratMax(b, key);
      break;
    default:
      cmp = statMax(a, key) - statMax(b, key);
  }
  return dir === "asc" ? cmp : -cmp;
}

function SortTh({
  label,
  sortKey,
  activeKey,
  dir,
  onSort,
  className,
  hintTitle,
  hintBody,
  hoverTone,
}: {
  label: string;
  sortKey: SortKey;
  activeKey: SortKey;
  dir: SortDir;
  onSort: (k: SortKey) => void;
  className?: string;
  hintTitle?: string;
  hintBody?: string;
  hoverTone?: string;
}) {
  const active = activeKey === sortKey;
  // The button has no handler of its own: Enter and Space fire a click that
  // bubbles to the <th>, which keeps the whole cell clickable by mouse.
  const inner = (
    <button type="button" className="th-btn">
      <span className="th-inner">
        <span className="th-label">{label}</span>
        <span className="th-dir" aria-hidden>
          {active ? (dir === "asc" ? "↑" : "↓") : ""}
        </span>
      </span>
    </button>
  );
  return (
    <th
      className={`sortable ${className || ""}${active ? " sorted" : ""}`}
      aria-sort={active ? (dir === "asc" ? "ascending" : "descending") : undefined}
      onClick={() => onSort(sortKey)}
    >
      {hintBody ? (
        <HoverTip
          title={hintTitle || label}
          body={<p>{hintBody}</p>}
          cardClass={hoverTone ? `hover-tone-${hoverTone}` : undefined}
        >
          {inner}
        </HoverTip>
      ) : (
        inner
      )}
    </th>
  );
}

/** Gold stars for a league whose alerts landed 80%+ of the time lately, with
 * the record on hover (a tap on phones). Unrated leagues show nothing. */
function LeagueStars({
  league,
  rating,
}: {
  league?: string | null;
  rating?: LeagueRating | null;
}) {
  if (!rating || rating.stars < 1) return null;
  const name = (league || "This league").split(" - ")[0];
  const label = `${rating.stars} stars: ${rating.landed} of ${rating.settled} alerts landed in the last ${rating.days} days`;
  return (
    <HoverTip
      tapToOpen
      anchorClass="league-stars-anchor"
      cardClass="hover-card-league"
      title={`${name} · last ${rating.days} days`}
      body={
        <>
          <p className="league-stars-big">
            {rating.landed} of {rating.settled} alerts landed ({rating.pct}%)
          </p>
          <p>
            Across {rating.matches} matches. Landed means the goal the alert called for came in time.
          </p>
          <p className="muted">
            ★★★★★ 95%+ · ★★★★ 90%+ · ★★★ 80%+. A league needs 8 alerts from 4
            matches to be rated.
          </p>
        </>
      }
    >
      <span className="league-stars" role="img" aria-label={label}>
        {"★".repeat(Math.min(5, rating.stars))}
      </span>
    </HoverTip>
  );
}

function LeagueCell({
  league,
  countryCode,
  countryLogo,
  rating,
}: {
  league?: string | null;
  countryCode?: string | null;
  countryLogo?: string | null;
  rating?: LeagueRating | null;
}) {
  const [flagFailed, setFlagFailed] = useState(false);
  const src = countryLogo || flagCdnUrl(countryCode);
  return (
    <td className="col-league">
      <div className="band">
        {rating && rating.stars > 0 ? (
          <div className="band-line">
            <LeagueStars league={league} rating={rating} />
          </div>
        ) : null}
        <div className="band-line">
          {src && !flagFailed ? (
            <img
              className="flag-img"
              src={src}
              alt={countryCode || ""}
              loading="lazy"
              onError={() => setFlagFailed(true)}
            />
          ) : (
            <span className="flag-fallback">{flagEmoji(countryCode) || "•"}</span>
          )}
        </div>
        <div className="band-line">
          <span
            className="league-name"
            title={league || ""}
            style={{ WebkitBoxOrient: "vertical" }}
          >
            {league || "—"}
          </span>
        </div>
      </div>
    </td>
  );
}

type HoverH2H = {
  home_wins: number;
  draws: number;
  away_wins: number;
  sample: number;
  home_rank?: number | null;
  away_rank?: number | null;
};

function leagueRankLabel(rank?: number | null): string {
  if (rank == null || rank < 1) return "";
  const mod = rank % 100;
  const suffix =
    mod >= 11 && mod <= 13 ? "th" : ({ 1: "st", 2: "nd", 3: "rd" }[rank % 10] ?? "th");
  return `${rank}${suffix}`;
}

const hoverH2hCache = new Map<string, HoverH2H | "empty">();

function TeamBadge({
  name,
  src,
  className,
}: {
  name: string;
  src?: string | null;
  className?: string;
}) {
  const [failed, setFailed] = useState(!src);
  const initial = (name || "?").charAt(0).toUpperCase();
  return (
    <span
      className={`badge-wrap${failed || !src ? " is-fallback" : ""}${className ? ` ${className}` : ""}`}
    >
      {src && !failed ? (
        <img
          className="badge-img"
          src={src}
          alt=""
          loading="lazy"
          onError={() => setFailed(true)}
        />
      ) : null}
      <span className="badge-fallback" aria-hidden>
        {initial}
      </span>
    </span>
  );
}

function MatchHoverBody({ match }: { match: LiveMatch }) {
  const homeLogo =
    match.home_team_logo ||
    apifootballBadgeUrl(match.home_team_id, match.home_team);
  const awayLogo =
    match.away_team_logo ||
    apifootballBadgeUrl(match.away_team_id, match.away_team);
  const ko = kickoffHomeAway(match.odds);
  const display = stoppageDisplayFromEvents(match.minute_display, match);
  const face = clockFace(match.minute, match.status_short, display);
  const flagSrc = match.country_logo || flagCdnUrl(match.country_code);
  const [flagFailed, setFlagFailed] = useState(false);
  const cached = hoverH2hCache.get(match.match_id);
  const [h2h, setH2h] = useState<HoverH2H | "empty" | "loading">(
    cached ?? "loading",
  );

  useEffect(() => {
    const hit = hoverH2hCache.get(match.match_id);
    if (hit) {
      setH2h(hit);
      return;
    }
    const controller = new AbortController();
    setH2h("loading");
    void (async () => {
      try {
        const res = await fetch(
          `/api/match/${encodeURIComponent(match.match_id)}/h2h`,
          { signal: controller.signal },
        );
        if (!res.ok) {
          if (!controller.signal.aborted) setH2h("empty");
          return;
        }
        const body = (await res.json()) as {
          data?: {
            summary?: HoverH2H;
            home_rank?: number | null;
            away_rank?: number | null;
          };
        };
        const summary = body.data?.summary;
        const homeRank = Number(body.data?.home_rank) || null;
        const awayRank = Number(body.data?.away_rank) || null;
        const next: HoverH2H | "empty" =
          summary && (Number(summary.sample) > 0 || homeRank || awayRank)
            ? {
                home_wins: Number(summary.home_wins) || 0,
                draws: Number(summary.draws) || 0,
                away_wins: Number(summary.away_wins) || 0,
                sample: Number(summary.sample) || 0,
                home_rank: homeRank,
                away_rank: awayRank,
              }
            : "empty";
        hoverH2hCache.set(match.match_id, next);
        if (!controller.signal.aborted) setH2h(next);
      } catch {
        if (!controller.signal.aborted) setH2h("empty");
      }
    })();
    return () => controller.abort();
  }, [match.match_id]);

  const h2hBlock =
    h2h === "loading" ? (
      <div className="match-hover-h2h">
        <div className="match-hover-h2h-title">Head to head</div>
        <p className="muted">Loading</p>
      </div>
    ) : h2h === "empty" ? (
      <div className="match-hover-h2h">
        <div className="match-hover-h2h-title">Head to head</div>
        <p className="muted">No meetings yet</p>
      </div>
    ) : (
      <div className="match-hover-h2h">
        <div className="match-hover-h2h-title">
          Head to head ({h2h.sample})
        </div>
        <div className="match-hover-h2h-counts">
          <div>
            <strong className="is-home">{h2h.home_wins}</strong>
            <span>{match.home_team}</span>
          </div>
          <div>
            <strong>{h2h.draws}</strong>
            <span>Draw</span>
          </div>
          <div>
            <strong className="is-away">{h2h.away_wins}</strong>
            <span>{match.away_team}</span>
          </div>
        </div>
      </div>
    );

  return (
    <div className="match-hover">
      {match.league || match.country_name ? (
        <div className="match-hover-league">
          {flagSrc && !flagFailed ? (
            <img
              className="flag-img"
              src={flagSrc}
              alt=""
              onError={() => setFlagFailed(true)}
            />
          ) : flagEmoji(match.country_code) ? (
            <span className="flag-fallback">{flagEmoji(match.country_code)}</span>
          ) : null}
          <span>{match.league || match.country_name}</span>
        </div>
      ) : null}
      <div className="match-hover-header">
        <div className="match-hover-side">
          <TeamBadge name={match.home_team} src={homeLogo} className="match-hover-crest" />
          <span className={`match-hover-name${sideStepClass("home", ko.home, ko.away)}`}>
            {match.home_team}
          </span>
          {hoverRank(h2h, "home") ? (
            <span className="match-hover-rank">{hoverRank(h2h, "home")}</span>
          ) : null}
        </div>
        <div className="match-hover-center">
          <div className="match-hover-score">{match.score}</div>
          <div className="match-hover-clock">
            {face.label}
            {face.phase ? ` · ${face.phase}` : ""}
          </div>
        </div>
        <div className="match-hover-side">
          <TeamBadge name={match.away_team} src={awayLogo} className="match-hover-crest" />
          <span className={`match-hover-name${sideStepClass("away", ko.home, ko.away)}`}>
            {match.away_team}
          </span>
          {hoverRank(h2h, "away") ? (
            <span className="match-hover-rank">{hoverRank(h2h, "away")}</span>
          ) : null}
        </div>
      </div>
      {h2hBlock}
    </div>
  );
}

function hoverRank(h2h: HoverH2H | "empty" | "loading", side: "home" | "away"): string {
  if (typeof h2h !== "object") return "";
  return leagueRankLabel(side === "home" ? h2h.home_rank : h2h.away_rank);
}

function UnderdogMark({ run }: { run: NonNullable<ReturnType<typeof underdogRun>> }) {
  const line = (label: string, pair: readonly [number, number]) => (
    <div>
      <span>{label}</span>
      <b>
        {fmtCell(pair[0], 0)} - {fmtCell(pair[1], 0)}
      </b>
    </div>
  );
  return (
    <span
      className="underdog-mark"
      data-hover-stop
      onClick={(event) => event.stopPropagation()}
      onMouseDown={(event) => event.stopPropagation()}
    >
      <HoverTip
        cardClass="hover-card-underdog"
        body={
          <div className="underdog-tip">
            <p className="underdog-tip-title">Underdog of {run.price.toFixed(2)}</p>
            <p className="underdog-tip-sub">Overperforming the favourite</p>
            <div className="underdog-tip-rows">
              {line("Possession", run.possession)}
              {line("Shots on target", run.shots)}
              {line("Corners", run.corners)}
              {run.favouriteHasMoreCards ? (
                <div>
                  <span>Cards</span>
                  <b>Favourite has more</b>
                </div>
              ) : null}
            </div>
          </div>
        }
      >
        <span className="underdog-glyph" role="img" aria-label="Underdog overperforming">
          🐕
        </span>
      </HoverTip>
    </span>
  );
}

/** Red cards a side has had: the feed's count, or the red-card events when
 * the count is missing. */
function redCards(match: LiveMatch, side: BoardSide): number {
  const counted = statLineValue(match, "red_cards", side);
  if (counted != null) return counted;
  return (match.card_events || []).filter(
    (event) => event.side === side && /red|second/i.test(event.detail || ""),
  ).length;
}

/** A tilted red card beside a team's name; one card per red, up to two. */
function RedCardMark({ count }: { count: number }) {
  if (count < 1) return null;
  const label = count === 1 ? "Red card" : `${count} red cards`;
  return (
    <span className="red-card-mark" role="img" aria-label={label} title={label}>
      {Array.from({ length: Math.min(count, 2) }, (_, i) => (
        <svg key={i} viewBox="0 0 12 15" width="10.5" height="13" aria-hidden>
          <g transform="rotate(14 6 7.5)">
            <rect x="1.6" y="1.4" width="8.8" height="12.2" rx="1.6" fill="#d62b2b" stroke="#0b0f14" strokeWidth="1.1" />
            <rect x="2.6" y="2.4" width="1.3" height="10.2" rx="0.6" fill="#f07a7a" />
          </g>
        </svg>
      ))}
    </span>
  );
}

function TeamStack({
  match,
  scorer,
}: {
  match: LiveMatch;
  scorer?: GoalSide | null;
}) {
  const homeLogo =
    match.home_team_logo ||
    apifootballBadgeUrl(match.home_team_id, match.home_team);
  const awayLogo =
    match.away_team_logo ||
    apifootballBadgeUrl(match.away_team_id, match.away_team);
  const ko = kickoffHomeAway(match.odds);
  const run = underdogRun(match);
  const homeScorer = scorer === "home" || scorer === "both";
  const awayScorer = scorer === "away" || scorer === "both";
  return (
    <HoverTip cardClass="hover-card-match" body={<MatchHoverBody match={match} />}>
      <div className="team-stack">
        <div className="team-line">
          <TeamBadge name={match.home_team} src={homeLogo} />
          <span
            className={`team-label${sideStepClass("home", ko.home, ko.away)}${homeScorer ? " is-scorer" : ""}`}
          >
            {match.home_team}
          </span>
          <RedCardMark count={redCards(match, "home")} />
          {homeScorer ? (
            <span className="goal-ball" role="img" aria-label="Goal">
              ⚽
            </span>
          ) : null}
          {run?.side === "home" ? <UnderdogMark run={run} /> : null}
          <PickTag matchId={match.match_id} score={match.score} minute={match.minute} side="home" cards={liveCards(match)} />
          <ComebackTag
            mark={match.comeback}
            side="home"
            score={match.score}
            homeTeam={match.home_team}
            awayTeam={match.away_team}
          />
          <FirstHalfTag
            matchId={match.match_id}
            score={match.score}
            status={match.status_short}
            goals={match.goal_events}
          />
        </div>
        <div className="team-line">
          <TeamBadge name={match.away_team} src={awayLogo} />
          <span
            className={`team-label${sideStepClass("away", ko.home, ko.away)}${awayScorer ? " is-scorer" : ""}`}
          >
            {match.away_team}
          </span>
          <RedCardMark count={redCards(match, "away")} />
          {awayScorer ? (
            <span className="goal-ball" role="img" aria-label="Goal">
              ⚽
            </span>
          ) : null}
          {run?.side === "away" ? <UnderdogMark run={run} /> : null}
          <PickTag matchId={match.match_id} score={match.score} minute={match.minute} side="away" cards={liveCards(match)} />
          <ComebackTag
            mark={match.comeback}
            side="away"
            score={match.score}
            homeTeam={match.home_team}
            awayTeam={match.away_team}
          />
        </div>
      </div>
    </HoverTip>
  );
}

function windowHover(key: string, match: LiveMatch) {
  const span = key === "delta_5min" ? 5 : key === "pressure_index" ? 10 : 0;
  if (!span) return {};
  const block = span === 5 ? match.last_5min : match.last_10min;
  if (!block) return {};
  return {
    homeNote: windowRecipe(block, "home"),
    awayNote: windowRecipe(block, "away"),
    windowHeading: windowLabel(block, span),
  };
}

/** Form Bar's word for a team that already has its expected goals (matches the API's note). */
const FORM_BAR_DONE = "Done";

/** Form Bar's word for a negative gap: ahead of pace so far. The hover note has the numbers. */
const FORM_BAR_AHEAD = "Ahead";

function stratCellText(
  cell: TeamCell | undefined,
  digits: number,
  extras: { suffix?: string; signed?: boolean },
): string {
  return cell?.delivered ? FORM_BAR_DONE : fmtStrat(cell?.value, digits, extras);
}

/**
 * Shade for one team's xG: full white only while xG is above the goals that team
 * has scored (the chances still "owe" a goal), dim otherwise.
 */
function xgStepClass(
  match: LiveMatch,
  side: BoardSide,
  value: number | null | undefined,
  margin: number,
): string {
  if (typeof value !== "number" || !Number.isFinite(value)) return " is-strat-step-83";
  const [home, away] = parseScore(match.score);
  const lead = Math.round((value - (side === "home" ? home : away)) * 100) / 100;
  return lead > 0 && lead >= margin ? "" : " is-strat-step-83";
}

/** Admin's xG margin (Various settings), read by every xG cell on the board. */
const XgMarginContext = createContext(0);

/** Shade for a strategy or xG value on the board. */
function cellStepClass(
  match: LiveMatch,
  key: string,
  side: BoardSide,
  value: number | null | undefined,
  threshold?: number | null,
  triggered?: boolean,
  xgMargin = 0,
): string {
  if (key === "xg") return xgStepClass(match, side, value, xgMargin);
  return stratValueStepClass(key, value, threshold, triggered);
}

/** Board text for one strategy cell; Form Bar swaps a negative gap for a word. */
/** The band block for a column: strategies from strategy_status, xG from its stat line. */
function stratBlock(match: LiveMatch, key: string): StrategyBlock | undefined {
  if (key !== "xg") return match.strategy_status?.[key];
  const line = match.stat_lines?.xg;
  if (!line) return undefined;
  const note = match.xg_source === "shots" ? XG_ROUGH_NOTE : null;
  return {
    teams: { home: { value: line.home, note }, away: { value: line.away, note } },
  };
}

function cellText(
  key: string,
  cell: TeamCell | undefined,
  digits: number,
  extras: { suffix?: string; signed?: boolean },
): string {
  if (key === "xg" && cell?.note === XG_ROUGH_NOTE && cell.value != null) {
    return `~${stratCellText(cell, digits, extras)}`;
  }
  if (key === "delta_goal" && !cell?.delivered && cell?.value != null && cell.value < 0) {
    return FORM_BAR_AHEAD;
  }
  return stratCellText(cell, digits, extras);
}

/** Form Bar's per-team reading ("0 of 1.5 expected · 1.0 by 60′") under each hover row. */
function noteHover(home: TeamCell | undefined, away: TeamCell | undefined) {
  if (!home?.note && !away?.note) return {};
  return { homeNote: home?.note ?? undefined, awayNote: away?.note ?? undefined };
}

function StratCell({
  match,
  block,
  col,
}: {
  match: LiveMatch;
  block?: StrategyBlock;
  col: (typeof STRAT_COLS)[number];
}) {
  const home = block?.teams?.home;
  const away = block?.teams?.away;
  const extras = { suffix: col.suffix, signed: col.signed };
  const fires = col.key !== "xg";
  const xgMargin = useContext(XgMarginContext);
  const lead = hoverLead(
    fires ? home : { value: home?.value },
    fires ? away : { value: away?.value },
  );
  return (
    <td className={`col-strat col-tone-${col.tone}`}>
      <HoverTip
        title={`${col.name} - ${match.home_team} vs ${match.away_team}`}
        cardClass={`hover-tone-${col.tone}`}
        body={
          <HoverLedger
            tip={col.tip}
            homeName={match.home_team}
            awayName={match.away_team}
            homeValue={cellText(col.key, home, col.digits, extras)}
            awayValue={cellText(col.key, away, col.digits, extras)}
            homeLead={lead.home}
            awayLead={lead.away}
            homePct={hoverBarPct(home?.value, col.scale)}
            awayPct={hoverBarPct(away?.value, col.scale)}
            {...windowHover(col.key, match)}
            {...noteHover(home, away)}
          />
        }
      >
        <div className="band">
          <div
            className={`band-line team-row${fires && home?.triggered ? " trig" : ""}${cellStepClass(match, col.key, "home", home?.value, block?.threshold, fires && home?.triggered, xgMargin)}`}
          >
            <span className="tag">H</span>
            <span className="val">{cellText(col.key, home, col.digits, extras)}</span>
          </div>
          <div
            className={`band-line team-row${fires && away?.triggered ? " trig" : ""}${cellStepClass(match, col.key, "away", away?.value, block?.threshold, fires && away?.triggered, xgMargin)}`}
          >
            <span className="tag">A</span>
            <span className="val">{cellText(col.key, away, col.digits, extras)}</span>
          </div>
        </div>
      </HoverTip>
    </td>
  );
}

const STAT_STEP_KEYS = new Set([
  "shots_on_target",
  "shots_off_target",
  "attacks",
  "dangerous_attacks",
  "corners",
  "possession",
]);

/** Dim the smaller stat when the leader holds 60% or more of the pair. Cards never step. */
function statSideStepClass(
  key: string,
  side: "home" | "away",
  home?: number | null,
  away?: number | null,
): string {
  if (!STAT_STEP_KEYS.has(key)) return "";
  if (typeof home !== "number" || typeof away !== "number") return "";
  if (!Number.isFinite(home) || !Number.isFinite(away) || home < 0 || away < 0) return "";
  if (home === away) return "";
  const total = home + away;
  if (total <= 0) return "";
  if (key !== "possession" && total < 4) return "";
  const share = Math.max(home, away) / total;
  if (share < 0.6) return "";
  const step = share >= 0.8 ? "stat-step-83" : share >= 0.7 ? "stat-step-48" : "stat-step-39";
  const leaderIsHome = home > away;
  const sideIsLeader = side === "home" ? leaderIsHome : !leaderIsHome;
  return sideIsLeader ? "" : ` is-${step}`;
}

/** Fallback fire bars when a row has no threshold yet. Live payload overrides these. */
const STRAT_STEP_FALLBACK: Record<string, number> = {
  rule_of_three: 1.2,
  delta_5min: 6.8,
  pressure_index: 68,
  delta_goal: 1,
  xg: 1.5,
  kscore: 40,
};

/**
 * Gray step for strategy numbers: dark near zero, full ink at the fire bar.
 * UrG uses the darkest step when negative. Triggered rows keep the orange trig style.
 */
function stratValueStepClass(
  key: string,
  value: number | null | undefined,
  threshold?: number | null,
  triggered?: boolean,
): string {
  if (triggered) return "";
  if (typeof value !== "number" || !Number.isFinite(value)) return "";

  if (key === "rule_of_three" && value < 0) return " is-strat-step-83";

  const barRaw =
    typeof threshold === "number" && Number.isFinite(threshold) && threshold > 0
      ? threshold
      : STRAT_STEP_FALLBACK[key];
  const bar = typeof barRaw === "number" && barRaw > 0 ? barRaw : 0;
  if (!(bar > 0)) return "";

  if (value <= 0) return " is-strat-step-83";

  // Full ink once the value is clearly in fire range; keep near-zero dark.
  // Example with Δ5 bar 6.8: 5.5 is full, 0.0 is darkest.
  const progress = value / bar;
  if (progress >= 0.8) return "";
  if (progress >= 0.55) return " is-strat-step-39";
  if (progress >= 0.3) return " is-strat-step-48";
  return " is-strat-step-83";
}

function StatCell({
  statKey,
  line,
  start,
}: {
  statKey: string;
  line?: SideValue;
  start?: boolean;
}) {
  return (
    <td className={`col-stat${start ? " col-stat-start" : ""}`}>
      <div className="band">
        <div className={`band-line${statSideStepClass(statKey, "home", line?.home, line?.away)}`}>
          {fmtCell(line?.home, 0)}
        </div>
        <div className={`band-line${statSideStepClass(statKey, "away", line?.home, line?.away)}`}>
          {fmtCell(line?.away, 0)}
        </div>
      </div>
    </td>
  );
}

function ScoreDigit({
  value,
  from,
  rolling,
}: {
  value: number;
  from: number;
  rolling: boolean;
}) {
  const shown = String(value);
  if (!rolling || from === value) {
    return (
      <div className={`band-line score-n${rolling ? " is-goal" : ""}`}>
        {shown}
      </div>
    );
  }
  return (
    <div className="band-line score-n score-roll">
      <span className="score-roll-track">
        <span>{from}</span>
        <span className="is-goal">{shown}</span>
        <span className="is-goal">{shown}</span>
        <span className="is-goal">{shown}</span>
        <span className="is-goal">{shown}</span>
        <span className="is-goal">{shown}</span>
      </span>
    </div>
  );
}

function ScoreCell({
  score,
  flash,
}: {
  score: string;
  flash?: GoalFlash | null;
}) {
  const [home, away] = parseScore(score);
  const rollHome = Boolean(
    flash && (flash.side === "home" || flash.side === "both"),
  );
  const rollAway = Boolean(
    flash && (flash.side === "away" || flash.side === "both"),
  );
  return (
    <td className="col-score">
      <div className="band">
        <ScoreDigit
          key={rollHome ? `h-${flash?.until ?? 0}` : "h"}
          value={home}
          from={flash?.fromHome ?? home}
          rolling={rollHome}
        />
        <ScoreDigit
          key={rollAway ? `a-${flash?.until ?? 0}` : "a"}
          value={away}
          from={flash?.fromAway ?? away}
          rolling={rollAway}
        />
      </div>
    </td>
  );
}

function displayClockToken(display?: string | null): string {
  return (display || "").replace(/′/g, "'").replace(/\s+/g, "").replace(/'$/, "");
}

function formatInjuryClock(raw?: string | null): string {
  const token = displayClockToken(raw);
  const plus = token.indexOf("+");
  if (plus < 0) return token ? `${token}'` : "";
  const base = token.slice(0, plus);
  const added = token.slice(plus + 1);
  return added ? `${base}'+${added}'` : `${base}+'`;
}

function stoppageDisplayFromEvents(
  display?: string | null,
  match?: Pick<LiveMatch, "goal_events" | "card_events" | "last_goal">,
): string {
  const token = displayClockToken(display);
  if (!token.includes("+")) return (display || "").trim();
  const [baseS, stated = ""] = token.split("+", 2);
  const base = Number(baseS);
  if (!Number.isFinite(base)) return token;
  let added = /^\d+$/.test(stated) ? Number(stated) : 0;
  const minutes = [
    ...(match?.goal_events || []).map((event) => event.minute),
    ...(match?.card_events || []).map((event) => event.minute),
    match?.last_goal?.minute,
  ];
  for (const minute of minutes) {
    if (typeof minute === "number" && minute > base && minute <= base + 15) {
      added = Math.max(added, minute - base);
    }
  }
  return added ? `${base}+${added}` : `${base}+`;
}

function isFirstHalfInjury(
  minute: number,
  status?: string | null,
  display?: string | null,
): boolean {
  if (displayClockToken(display).startsWith("45+")) return true;
  return (status || "").toUpperCase() === "1H" && minute > 45;
}

function isSecondHalfInjury(
  minute: number,
  status?: string | null,
  display?: string | null,
): boolean {
  if (displayClockToken(display).startsWith("90+")) return true;
  return (status || "").toUpperCase() === "2H" && minute > 90;
}

/** Same rule as kalchas_core.sweet_spot.in_sweet_spot: the next-goal price
 * decides when there is one, the clock windows when there is not. */
function inSweetSpot(match: LiveMatch, windows: SweetSpot): boolean {
  const status = (match.status_short || "").toUpperCase();
  if (status === "ET") return false;
  const injury =
    isFirstHalfInjury(match.minute, match.status_short, match.minute_display) ||
    isSecondHalfInjury(match.minute, match.status_short, match.minute_display);
  if (injury && !windows.include_injury_time) return false;
  const minPrice = Number(windows.min_next_goal_price ?? 0);
  const price = match.next_goal_price;
  if (minPrice > 1 && typeof price === "number" && Number.isFinite(price)) {
    return price >= minPrice;
  }
  if (injury) return true;
  const minute = match.minute;
  return (
    (windows.ht1_start <= minute && minute <= windows.ht1_end) ||
    (windows.ht2_start <= minute && minute <= windows.ht2_end)
  );
}

function clockFace(
  minute: number,
  status?: string | null,
  display?: string | null,
): { label: string; phase: string } {
  const statusU = (status || "").toUpperCase();
  if (statusU === "HT") return { label: "☕", phase: "HT" };
  if (statusU === "FT") return { label: "FT", phase: "Full" };

  let phase = statusU || "LIVE";
  if (statusU === "1H" || statusU === "2H" || statusU === "ET") {
    phase = statusU;
  } else if (/^\d+$/.test(statusU)) {
    const elapsed = Number(statusU);
    phase = elapsed <= 45 ? "1H" : elapsed <= 90 ? "2H" : "ET";
  } else if (minute > 45 && minute <= 90) {
    phase = "2H";
  } else if (minute > 90) {
    phase = statusU === "2H" ? "2H" : "ET";
  } else if (minute > 0) {
    phase = "1H";
  }

  const raw = (display || "").trim().replace(/′/g, "'").replace(/'$/, "");
  if (raw.includes("+")) {
    return { label: formatInjuryClock(raw), phase };
  }
  if (statusU === "1H" && minute > 45) {
    return { label: formatInjuryClock(`45+${minute - 45}`), phase: "1H" };
  }
  if (statusU === "2H" && minute > 90) {
    return { label: formatInjuryClock(`90+${minute - 90}`), phase: "2H" };
  }
  if (/^\d+$/.test(statusU)) {
    return { label: `${Number(statusU)}'`, phase };
  }
  return { label: `${minute}'`, phase };
}

function TimeCell({ match, sweetSpot }: { match: LiveMatch; sweetSpot: SweetSpot }) {
  const display = stoppageDisplayFromEvents(match.minute_display, match);
  const face = clockFace(match.minute, match.status_short, display);
  const band = (
    <div className="band">
      <div className="band-line time-min">{face.label}</div>
      <div className="band-line time-phase">{face.phase}</div>
    </div>
  );
  const price = match.next_goal_price;
  const minPrice = Number(sweetSpot.min_next_goal_price ?? 0);
  if (typeof price !== "number" || !Number.isFinite(price)) {
    return <td className="col-time">{band}</td>;
  }
  const firstHalf = ["1H", "HT"].includes((match.status_short || "").toUpperCase());
  const goals = match.score
    .split("-")
    .map((n) => Number(n))
    .reduce((a, b) => a + (Number.isFinite(b) ? b : 0), 0);
  const market = `Over ${goals + 0.5} ${firstHalf ? "by half-time" : "to full time"}`;
  const book = match.next_goal_book_price;
  const priced =
    typeof book === "number" && Number.isFinite(book) && Math.abs(book - price) >= 0.005
      ? `${price.toFixed(2)} without the bookmaker's margin (bookmaker ${book.toFixed(2)})`
      : price.toFixed(2);
  const verdict =
    minPrice > 1
      ? price >= minPrice
        ? `In the sweet spot (from ${minPrice.toFixed(2)}).`
        : `Sweet spot from ${minPrice.toFixed(2)}.`
      : "";
  return (
    <td className="col-time">
      <HoverTip
        title={`Next goal ${price.toFixed(2)}`}
        body={
          <p>
            {market}: {priced}. {verdict}
          </p>
        }
      >
        {band}
      </HoverTip>
    </td>
  );
}

function hasOddsLine(line?: OddsLine | null): boolean {
  return Boolean(line && (line.home != null || line.draw != null || line.away != null));
}

function OddsPills({ line }: { line: OddsLine }) {
  const pill = (v: number | undefined | null) =>
    v === undefined || v === null || Number.isNaN(v) ? "-" : Number(v).toFixed(2);
  return (
    <div className="band-line odds-row">
      <span className="odds-pill">{pill(line.home)}</span>
      <span className="odds-pill">{pill(line.draw)}</span>
      <span className="odds-pill">{pill(line.away)}</span>
    </div>
  );
}

function OddsCell({ odds }: { odds?: OddsFlat | null }) {
  const kickoff = odds?.kickoff ?? (hasOddsLine(odds) ? odds : null);
  const live = odds?.live ?? null;
  const showKo = hasOddsLine(kickoff);
  const showLive = hasOddsLine(live);
  if (!showKo && !showLive) {
    return (
      <td className="col-odds">
        <div className="band band-center">
          <div className="band-span muted">-</div>
        </div>
      </td>
    );
  }
  return (
    <td className="col-odds">
      <div className="band band-center odds-stack">
        {showKo && kickoff ? (
          <div className="odds-pair">
            <span className="odds-tag">KO</span>
            <OddsPills line={kickoff} />
          </div>
        ) : null}
        {showLive && live ? (
          <div className="odds-pair">
            <span className="odds-tag">Live</span>
            <OddsPills line={live} />
          </div>
        ) : null}
      </div>
    </td>
  );
}

function KCell({ match }: { match: LiveMatch }) {
  const score = matchK(match);
  const k = match.strategy_status?.kscore;
  const lead = hoverLead(k?.teams?.home, k?.teams?.away);
  return (
    <td className="col-k col-strat col-tone-k">
      <HoverTip
        title={`K Index - ${match.home_team} vs ${match.away_team}`}
        cardClass="hover-tone-k"
        body={
          <HoverLedger
            tip="The number is the % chance of a goal by either team in the next 20 minutes, before the half ends: kickoff prices, clock and score, nudged up by recent shots on target. Sorting by K puts the likeliest goals on top. The bars are each team's own K, which rises only with its shooting and is what K alerts fire on."
            extra={
              <p className="hover-match-k">
                Goal in the next 20′: {score >= 5 ? `${score}%` : "—"}
              </p>
            }
            homeName={match.home_team}
            awayName={match.away_team}
            homeValue={fmtCell(k?.teams?.home?.value, 0)}
            awayValue={fmtCell(k?.teams?.away?.value, 0)}
            homeLead={lead.home}
            awayLead={lead.away}
            homePct={hoverBarPct(k?.teams?.home?.value, K_SCALE)}
            awayPct={hoverBarPct(k?.teams?.away?.value, K_SCALE)}
          />
        }
      >
        <div className="band band-center">
          <div
            className={`band-span k-num${score < 5 ? " muted" : ""}${score < 5 ? "" : stratValueStepClass("kscore", score, GOAL_SOON_BAR, false)}`}
          >
            {score < 5 ? "—" : score}
          </div>
        </div>
      </HoverTip>
    </td>
  );
}

function TslgCell({ match }: { match: LiveMatch }) {
  const t = tslgMinutes(match);
  const homeCd = t.home != null && t.home < TSLG_COOLDOWN;
  const awayCd = t.away != null && t.away < TSLG_COOLDOWN;
  return (
    <td className="col-tslg col-strat col-tone-tslg">
      <HoverTip
        title={`TSLG - ${match.home_team} vs ${match.away_team}`}
        cardClass="hover-tone-tslg"
        body={
          <HoverLedger
            tip="Minutes since that team last scored. Alerts stay quiet for 10 minutes after a goal."
            homeName={match.home_team}
            awayName={match.away_team}
            homeValue={t.home == null ? "—" : `${t.home}'`}
            awayValue={t.away == null ? "—" : `${t.away}'`}
            homeLead={homeCd}
            awayLead={awayCd}
          />
        }
      >
        <div className="band">
          <div className={`band-line${homeCd ? " tslg-cd" : ""}`}>
            {t.home == null ? "—" : `${t.home}'`}
          </div>
          <div className={`band-line${awayCd ? " tslg-cd" : ""}`}>
            {t.away == null ? "—" : `${t.away}'`}
          </div>
        </div>
      </HoverTip>
    </td>
  );
}

function clockTime(iso?: string | null): string {
  if (!iso) return "";
  const at = new Date(iso);
  return Number.isNaN(at.getTime())
    ? ""
    : at.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
}

function minutesAgo(iso?: string | null): number | null {
  if (!iso) return null;
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return null;
  return Math.max(0, Math.floor((Date.now() - at.getTime()) / 60_000));
}

function signalProgress(alert: RecentAlert): string {
  const fireScore = alert.score || "–";
  const fireMin = `${alert.minute}′`;
  const liveScore = alert.current_score || "";
  if (liveScore && liveScore !== fireScore) {
    const atGoal =
      alert.goal_minute != null && Number.isFinite(alert.goal_minute)
        ? `${alert.goal_minute}′`
        : "";
    return atGoal
      ? `${fireScore} (${fireMin}) → ${liveScore} (${atGoal})`
      : `${fireScore} (${fireMin}) → ${liveScore}`;
  }
  return `${fireScore} (${fireMin})`;
}

function clipTeamName(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  if (parts.length < 3) return parts.join(" ");
  return parts.slice(0, 2).join(" ");
}

function sideName(
  side: string | null | undefined,
  home: string,
  away: string,
): string | null {
  if (side === "home") return home;
  if (side === "away") return away;
  return null;
}

function triggerClip(alert: RecentAlert): string | null {
  if (alert.team === "home") return clipTeamName(alert.home_team || "Home");
  if (alert.team === "away") return clipTeamName(alert.away_team || "Away");
  return null;
}

function kindOf(alert: RecentAlert): string {
  if (alert.kind) return alert.kind;
  if (alert.state === "Confirmed") return "confirmed";
  if (alert.state === "Monitoring") return "monitoring";
  return "no_goal";
}

function punchAlert(rows: RecentAlert[]): RecentAlert {
  return [...rows].sort(
    (a, b) => (KIND_RANK[kindOf(a)] ?? 9) - (KIND_RANK[kindOf(b)] ?? 9),
  )[0];
}

function groupTone(kind: string, state: string): string {
  if (kind === "confirmed") return "confirmed";
  if (kind === "monitoring") return "monitoring";
  if (kind === "counter_scored") return "counter";
  return SIGNAL_TONE[state] || "expired";
}

function groupRecentAlerts(alerts: RecentAlert[]): RecentAlert[][] {
  const order: string[] = [];
  const byMatch = new Map<string, RecentAlert[]>();
  for (const alert of alerts) {
    const id = alert.match_id;
    if (!byMatch.has(id)) {
      order.push(id);
      byMatch.set(id, []);
    }
    byMatch.get(id)!.push(alert);
  }
  return order.map((id) => {
    const seen = new Set<string>();
    const unique: RecentAlert[] = [];
    for (const row of byMatch.get(id) || []) {
      const key = `${row.strategy}|${row.team || ""}`;
      if (seen.has(key)) continue;
      seen.add(key);
      unique.push(row);
    }
    return unique;
  });
}

function SignalPunch({ alert }: { alert: RecentAlert }) {
  const kind = kindOf(alert);
  const home = alert.home_team || "Home";
  const away = alert.away_team || "Away";
  const scorer = clipTeamName(
    sideName(alert.scoring_side, home, away) ||
      (alert.team === "home" ? home : alert.team === "away" ? away : "") ||
      "",
  );
  const opp = sideName(alert.opponent_side, home, away);
  if (kind === "confirmed") {
    return (
      <div className="signal-right">
        <div className="signal-goal-line">
          <span className="signal-check">✓</span>{" "}
          <span className="signal-punch">⚽GOAL!</span>
        </div>
        {scorer ? <div className="signal-scorer">{scorer}</div> : null}
      </div>
    );
  }
  if (kind === "monitoring") {
    return (
      <div className="signal-right">
        <span className="signal-punch is-watch">MONITORING</span>
      </div>
    );
  }
  if (kind === "counter_scored") {
    return (
      <div className="signal-right">
        <span className="signal-punch is-counter">
          {opp || "Opponent"} counter-scored
        </span>
      </div>
    );
  }
  if (kind === "too_late") {
    const at =
      alert.goal_minute != null && Number.isFinite(alert.goal_minute)
        ? ` (Goal at ${alert.goal_minute}')`
        : "";
    return (
      <div className="signal-right">
        <span className="signal-punch is-miss">Expired{at}</span>
      </div>
    );
  }
  if (kind === "half_ended") {
    return (
      <div className="signal-right">
        <span className="signal-punch is-miss">Expired (No goal by HT)</span>
      </div>
    );
  }
  return (
    <div className="signal-right">
      <span className="signal-punch is-miss">No goal</span>
    </div>
  );
}

function SignalRow({
  alerts,
  onOpen,
  liveOdds,
}: {
  alerts: RecentAlert[];
  onOpen: (matchId: string) => void;
  liveOdds?: OddsFlat | null;
}) {
  const primary = alerts[0];
  const oldest = alerts[alerts.length - 1];
  const headline = punchAlert(alerts);
  const kind = kindOf(headline);
  const tone = groupTone(kind, headline.state || "Monitoring");
  const latest = [...alerts].sort((a, b) => {
    const ta = Date.parse(a.created_at || "") || 0;
    const tb = Date.parse(b.created_at || "") || 0;
    return tb - ta;
  })[0];
  const lines = [...alerts].sort((a, b) => {
    const ta = Date.parse(a.created_at || "") || 0;
    const tb = Date.parse(b.created_at || "") || 0;
    return ta - tb;
  });
  const sentAt = clockTime(latest?.created_at);
  // Open: when it fired and how long ago. Goal: when it fired and when the goal
  // was confirmed. Any other ending: no time line at all.
  let meta: string | null = null;
  if (sentAt && kind === "monitoring") {
    const latestAgo = agoText(latest?.created_at);
    meta = `Triggered ${sentAt}${latestAgo ? ` · ${latestAgo}` : ""}`;
  } else if (sentAt && kind === "confirmed") {
    const confirmedAt = clockTime(headline.confirmed_at);
    meta = `Triggered ${sentAt}${confirmedAt ? ` · Confirmed ${confirmedAt}` : ""}`;
  }
  const progress = signalProgress({
    ...oldest,
    current_score: primary.current_score || oldest.current_score,
    goal_minute: headline.goal_minute ?? primary.goal_minute ?? oldest.goal_minute,
  });
  const liveKo = kickoffHomeAway(liveOdds);
  const homeKo = primary.kickoff_home ?? liveKo.home;
  const awayKo = primary.kickoff_away ?? liveKo.away;
  return (
    <article
      className={`signal signal--${tone}`}
      role="button"
      tabIndex={0}
      onClick={() => onOpen(primary.match_id)}
      onKeyDown={(e) => {
        if (e.target !== e.currentTarget) return;
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          onOpen(primary.match_id);
        }
      }}
    >
      <div className="signal-main">
        <div className="signal-headline">
          <span className="signal-teams">
            <span className={`signal-team${sideStepClass("home", homeKo, awayKo)}`}>
              {primary.home_team || "Home"}
            </span>
            {" vs "}
            <span className={`signal-team${sideStepClass("away", homeKo, awayKo)}`}>
              {primary.away_team || "Away"}
            </span>
          </span>
        </div>
        <div className="signal-progress">{progress}</div>
        <div className="signal-lines">
          {lines.map((alert) => {
            const clip = triggerClip(alert);
            return (
              <div key={alert.id} className="signal-line">
                {clip ? <span className="signal-line-team">{clip} </span> : null}
                {STRATEGY_CARD[alert.strategy] || alert.strategy}
                <span className="signal-sep"> · </span>
                <span className="signal-value">{fmtAlertValue(alert)}</span>
              </div>
            );
          })}
        </div>
        {meta ? <div className="signal-meta">{meta}</div> : null}
      </div>
      <SignalPunch alert={headline} />
    </article>
  );
}

function BoardSearch({
  value,
  onChange,
  locked,
}: {
  value: string;
  onChange: (next: string) => void;
  locked: boolean;
}) {
  const [open, setOpen] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const expanded = open || value.length > 0;

  useEffect(() => {
    if (expanded) inputRef.current?.focus();
  }, [expanded]);

  useEffect(() => {
    const onKey = (event: globalThis.KeyboardEvent) => {
      if (locked) return;
      const target = event.target as HTMLElement | null;
      const typing =
        target?.tagName === "INPUT" ||
        target?.tagName === "TEXTAREA" ||
        Boolean(target?.isContentEditable);
      if (event.key === "/" && !typing && !event.ctrlKey && !event.metaKey && !event.altKey) {
        event.preventDefault();
        setOpen(true);
        return;
      }
      if (event.key === "Escape" && expanded) {
        if (value) onChange("");
        setOpen(false);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [expanded, locked, onChange, value]);

  return (
    <div
      className={`board-search${expanded ? " is-open" : ""}${value ? " is-active" : ""}`}
    >
      <button
        type="button"
        className="board-search-toggle"
        aria-label={expanded ? "Close search" : "Search team or league"}
        aria-expanded={expanded}
        onClick={() => {
          if (expanded && !value) setOpen(false);
          else setOpen(true);
        }}
      >
        <svg width="14" height="14" viewBox="0 0 16 16" aria-hidden="true">
          <circle cx="6.5" cy="6.5" r="4.5" fill="none" stroke="currentColor" strokeWidth="1.6" />
          <path d="M10.2 10.2 14 14" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
        </svg>
      </button>
      {expanded ? (
        <input
          ref={inputRef}
          className="search-input board-search-input"
          type="search"
          value={value}
          onChange={(event) => onChange(event.target.value)}
          onBlur={() => {
            if (!value) setOpen(false);
          }}
          placeholder="Team or league"
          aria-label="Search team or league"
        />
      ) : null}
    </div>
  );
}

function PresenceTile({ presence }: { presence: Presence | null }) {
  if (!presence || presence.count <= 0) return null;
  const flags = presence.countries
    .map((c) => countryFlag(c.code))
    .filter(Boolean)
    .slice(0, 6)
    .join("");
  return (
    <div className="presence-tile" aria-label={`${presence.count} people on the board now`}>
      <div className="presence-count">{presence.count}</div>
      {flags ? <div className="presence-flags">{flags}</div> : null}
    </div>
  );
}

/* ---------------- Phone board ----------------
 * Phones get their own board: a frozen match column, a lens that picks which
 * columns fill the rest, and a tap that opens the match as a card in place.
 * Desktop never renders any of this.
 */

const PHONE_QUERY = "(max-width: 640px)";

function useMediaQuery(query: string): boolean {
  const [hit, setHit] = useState(() => window.matchMedia(query).matches);
  useEffect(() => {
    const mq = window.matchMedia(query);
    const sync = () => setHit(mq.matches);
    sync();
    mq.addEventListener("change", sync);
    return () => mq.removeEventListener("change", sync);
  }, [query]);
  return hit;
}

type MobileLens = "signals" | "stats" | "odds";
type MobileTab = "live" | "signals" | "pinned";
type MobileFilter = {
  label: string;
  hint?: string;
  group: "show" | "hide";
  on: boolean;
  set: (next: boolean) => void;
};

const MOBILE_STAT_COLS = STAT_COLS.filter((c) =>
  ["shots_on_target", "shots_off_target", "dangerous_attacks", "corners", "possession"].includes(c.key),
);

const MOBILE_CARD_BARS: { key: string; label: string }[] = [
  { key: "shots_on_target", label: "SOT" },
  { key: "dangerous_attacks", label: "Dangerous" },
  { key: "corners", label: "Corners" },
  { key: "possession", label: "Possession" },
];

const MOBILE_SORTS: { key: SortKey; label: string }[] = [
  { key: "kscore", label: "K·idx" },
  { key: "minute", label: "Minute" },
  { key: "delta_5min", label: "Δ5′" },
  { key: "pressure_index", label: "Δ10′" },
  { key: "rule_of_three", label: "UrG" },
  { key: "tslg", label: "TSLG" },
  { key: "league", label: "League" },
];

/** "90'+5'" reads as "90+5′" so it fits the narrow clock column. */
function mobileClock(match: LiveMatch): string {
  const display = stoppageDisplayFromEvents(match.minute_display, match);
  const face = clockFace(match.minute, match.status_short, display);
  return face.label.replace(/'(?=\+)/, "").replace(/'/g, "′");
}

function mobileStrat(
  match: LiveMatch,
  col: (typeof STRAT_COLS)[number],
  side: BoardSide,
  xgMargin = 0,
): { text: string; cls: string } {
  const block = stratBlock(match, col.key);
  const cell = block?.teams?.[side];
  const trig = col.key !== "xg" && Boolean(cell?.triggered);
  // Phone columns are narrow: xG drops to one decimal so "~1.87" does not clip.
  const digits = col.key === "xg" ? 1 : col.digits;
  const text = cellText(col.key, cell, digits, { suffix: col.suffix, signed: col.signed });
  const word = text === FORM_BAR_DONE || text === FORM_BAR_AHEAD ? " is-word" : "";
  return {
    text,
    cls: trig
      ? " is-trig"
      : `${cellStepClass(match, col.key, side, cell?.value, block?.threshold, false, xgMargin)}${word}`,
  };
}

function mobileK(match: LiveMatch): { text: string; cls: string } {
  const score = matchK(match);
  if (score < 5) return { text: "—", cls: " is-none" };
  return {
    text: String(score),
    cls: stratValueStepClass("kscore", score, GOAL_SOON_BAR, false),
  };
}

function MobileFlag({ match }: { match: LiveMatch }) {
  const [failed, setFailed] = useState(false);
  const src = match.country_logo || flagCdnUrl(match.country_code);
  if (!src || failed) {
    return <span className="m-flag-fallback">{flagEmoji(match.country_code) || "•"}</span>;
  }
  return (
    <img
      className="m-flag"
      src={src}
      alt={match.country_code || ""}
      loading="lazy"
      onError={() => setFailed(true)}
    />
  );
}

function MobileScore({ match, flash }: { match: LiveMatch; flash?: GoalFlash | null }) {
  const [home, away] = parseScore(match.score);
  const homeUp = Boolean(flash && (flash.side === "home" || flash.side === "both"));
  const awayUp = Boolean(flash && (flash.side === "away" || flash.side === "both"));
  return (
    <>
      <span className={homeUp ? "is-goal" : undefined}>{home}</span>
      <span className={awayUp ? "is-goal" : undefined}>{away}</span>
    </>
  );
}

function MobileLensHead({
  lens,
  sortKey,
  sortDir,
  onSort,
}: {
  lens: MobileLens;
  sortKey: SortKey;
  sortDir: SortDir;
  onSort: (k: SortKey) => void;
}) {
  const cols: { key?: SortKey; label: string; tone?: string }[] =
    lens === "signals"
      ? [
          { key: "kscore", label: "K", tone: "k" },
          ...STRAT_COLS.map((c) => ({ key: c.key as SortKey, label: c.label, tone: c.tone })),
        ]
      : lens === "stats"
        ? [
            ...MOBILE_STAT_COLS.map((c) => ({ key: c.key as SortKey, label: c.label })),
            { key: "tslg", label: "TSLG", tone: "tslg" },
          ]
        : [{ key: "odds", label: "1" }, { label: "X" }, { label: "2" }];
  return (
    <div className={`m-grid m-head is-${lens}`}>
      <div className="m-head-match">{lens === "odds" ? "Live · KO under" : "Match"}</div>
      {cols.map((c) => {
        const active = c.key === sortKey;
        return (
          <button
            key={c.label}
            type="button"
            className={`m-head-cell${c.tone ? ` m-tone-${c.tone}` : ""}${active ? " is-sorted" : ""}`}
            disabled={!c.key}
            onClick={() => c.key && onSort(c.key)}
          >
            {c.label}
            {active ? <span aria-hidden>{sortDir === "asc" ? "↑" : "↓"}</span> : null}
          </button>
        );
      })}
    </div>
  );
}

function MobileLensCells({ match, lens }: { match: LiveMatch; lens: MobileLens }) {
  const xgMargin = useContext(XgMarginContext);
  if (lens === "signals") {
    const k = mobileK(match);
    return (
      <>
        <div className="m-cell m-tone-k">
          <span className={`m-k${k.cls}`}>{k.text}</span>
        </div>
        {STRAT_COLS.map((c) => {
          const home = mobileStrat(match, c, "home", xgMargin);
          const away = mobileStrat(match, c, "away", xgMargin);
          return (
            <div key={c.key} className={`m-cell m-tone-${c.tone}`}>
              <span className={`m-v${home.cls}`}>{home.text}</span>
              <span className={`m-v${away.cls}`}>{away.text}</span>
            </div>
          );
        })}
      </>
    );
  }
  if (lens === "stats") {
    const t = tslgMinutes(match);
    return (
      <>
        {MOBILE_STAT_COLS.map((c) => {
          const line = match.stat_lines?.[c.key];
          return (
            <div key={c.key} className="m-cell">
              <span className={`m-v${statSideStepClass(c.key, "home", line?.home, line?.away)}`}>
                {fmtCell(line?.home, 0)}
              </span>
              <span className={`m-v${statSideStepClass(c.key, "away", line?.home, line?.away)}`}>
                {fmtCell(line?.away, 0)}
              </span>
            </div>
          );
        })}
        <div className="m-cell m-tone-tslg">
          <span className={`m-v${t.home != null && t.home < TSLG_COOLDOWN ? " is-trig" : ""}`}>
            {t.home == null ? "—" : `${t.home}′`}
          </span>
          <span className={`m-v${t.away != null && t.away < TSLG_COOLDOWN ? " is-trig" : ""}`}>
            {t.away == null ? "—" : `${t.away}′`}
          </span>
        </div>
      </>
    );
  }
  const odds = match.odds;
  const kickoff = odds?.kickoff ?? (hasOddsLine(odds) ? odds : null);
  const live = odds?.live ?? null;
  const price = (v?: number | null) => (v == null || Number.isNaN(v) ? "—" : Number(v).toFixed(2));
  return (
    <>
      {(["home", "draw", "away"] as const).map((k) => (
        <div key={k} className="m-cell">
          <span className="m-v">{price(live?.[k])}</span>
          <span className="m-v is-ko">{price(kickoff?.[k])}</span>
        </div>
      ))}
    </>
  );
}

function MobileRow({
  match,
  lens,
  fav,
  favLast,
  flash,
  onOpen,
}: {
  match: LiveMatch;
  lens: MobileLens;
  fav: boolean;
  favLast: boolean;
  flash?: GoalFlash | null;
  onOpen: () => void;
}) {
  const hot = Boolean(match.active_strategies?.length);
  const pick = usePick(match.match_id);
  return (
    <div
      role="button"
      tabIndex={0}
      className={[
        "m-grid m-row",
        `is-${lens}`,
        hot ? "is-hot" : "",
        pick ? "is-pick" : "",
        pick && isLook(pick) ? "is-look" : "",
        fav ? "is-fav" : "",
        favLast ? "is-fav-last" : "",
        flash ? "is-goal" : "",
      ]
        .filter(Boolean)
        .join(" ")}
      onClick={onOpen}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          onOpen();
        }
      }}
    >
      <div className="m-match">
        <div className="m-when">
          <LeagueStars league={match.league} rating={match.league_rating} />
          <MobileFlag match={match} />
          <span className="m-min">{mobileClock(match)}</span>
        </div>
        <div className="m-score">
          <MobileScore match={match} flash={flash} />
        </div>
        <div className="m-teams">
          <div className="m-team">
            <span>{match.home_team}</span>
            <RedCardMark count={redCards(match, "home")} />
          </div>
          <div className="m-team">
            <span>{match.away_team}</span>
            <RedCardMark count={redCards(match, "away")} />
          </div>
        </div>
      </div>
      <MobileLensCells match={match} lens={lens} />
    </div>
  );
}

function MobileCard({
  match,
  fav,
  flash,
  onToggleFav,
  onCollapse,
  onOpenFull,
}: {
  match: LiveMatch;
  fav: boolean;
  flash?: GoalFlash | null;
  onToggleFav: (e: MouseEvent) => void;
  onCollapse: () => void;
  onOpenFull: () => void;
}) {
  const [tipKey, setTipKey] = useState<string | null>(null);
  const xgMargin = useContext(XgMarginContext);
  const homeLogo = match.home_team_logo || apifootballBadgeUrl(match.home_team_id, match.home_team);
  const awayLogo = match.away_team_logo || apifootballBadgeUrl(match.away_team_id, match.away_team);
  const k = mobileK(match);
  const t = tslgMinutes(match);
  const odds = match.odds;
  const kickoff = odds?.kickoff ?? (hasOddsLine(odds) ? odds : null);
  const live = odds?.live ?? null;
  const line = (l?: OddsLine | null) =>
    [l?.home, l?.draw, l?.away]
      .map((v) => (v == null || Number.isNaN(v) ? "—" : Number(v).toFixed(2)))
      .join(" · ");
  const stat = (key: string, side: BoardSide) => statLineValue(match, key, side) ?? 0;
  const tip = STRAT_COLS.find((c) => c.key === tipKey);
  return (
    <article className={`m-card${fav ? " is-fav" : ""}${flash ? " is-goal" : ""}`}>
      <div className="m-card-head" role="button" tabIndex={0} onClick={onCollapse}>
        <div className="m-card-top">
          <MobileFlag match={match} />
          <span className="m-card-league">{match.league || "—"}</span>
          <LeagueStars league={match.league} rating={match.league_rating} />
          <span className="m-card-min">{mobileClock(match)}</span>
          <button
            type="button"
            className={`m-card-star${fav ? " on" : ""}`}
            aria-label={fav ? "Unpin" : "Pin"}
            onClick={onToggleFav}
          >
            {fav ? "★" : "☆"}
          </button>
        </div>
        <div className="m-card-mid">
          <div className="m-card-teams">
            <div>
              <TeamBadge name={match.home_team} src={homeLogo} />
              <span>{match.home_team}</span>
            </div>
            <div>
              <TeamBadge name={match.away_team} src={awayLogo} />
              <span>{match.away_team}</span>
            </div>
          </div>
          <div className="m-card-score">
            <MobileScore match={match} flash={flash} />
          </div>
          <div className="m-card-k">
            <b className={k.cls}>{k.text}</b>
            <span>K·IDX</span>
          </div>
        </div>
      </div>
      <div className="m-card-strip">
        {STRAT_COLS.map((c) => {
          const home = mobileStrat(match, c, "home", xgMargin);
          const away = mobileStrat(match, c, "away", xgMargin);
          return (
            <button
              key={c.key}
              type="button"
              className={`m-tone-${c.tone}${tipKey === c.key ? " is-open" : ""}`}
              onClick={() => setTipKey((cur) => (cur === c.key ? null : c.key))}
            >
              <span className="m-card-lab">{c.label}</span>
              <span className="m-card-hv">
                <span className={`m-v${home.cls}`}>{home.text}</span>
                <i>·</i>
                <span className={`m-v${away.cls}`}>{away.text}</span>
              </span>
            </button>
          );
        })}
      </div>
      {tip ? (
        <p className={`m-card-tip m-tone-${tip.tone}`}>
          <b>{tip.name}.</b> {tip.tip}
        </p>
      ) : null}
      <div className="m-card-body">
        {MOBILE_CARD_BARS.map((b) => {
          const h = stat(b.key, "home");
          const a = stat(b.key, "away");
          const max = Math.max(h, a, 1);
          return (
            <div key={b.key} className="m-bar">
              <span className="m-bar-n is-home">{h}</span>
              <span className="m-bar-track is-home">
                <i style={{ width: `${(h / max) * 100}%` }} />
              </span>
              <span className="m-bar-label">{b.label}</span>
              <span className="m-bar-track is-away">
                <i style={{ width: `${(a / max) * 100}%` }} />
              </span>
              <span className="m-bar-n is-away">{a}</span>
            </div>
          );
        })}
        <div className="m-card-facts">
          <span>
            KO <b>{line(kickoff)}</b>
          </span>
          <span>
            LIVE <b>{line(live)}</b>
          </span>
        </div>
        <div className="m-card-facts is-tight">
          <span>
            TSLG <b>{t.home == null ? "—" : `${t.home}′`}</b> · <b>{t.away == null ? "—" : `${t.away}′`}</b>
          </span>
          <span>
            Cards <b>{stat("yellow_cards", "home")}–{stat("yellow_cards", "away")}</b> · Red{" "}
            <b>{stat("red_cards", "home")}–{stat("red_cards", "away")}</b>
          </span>
        </div>
        <PickBox matchId={match.match_id} score={match.score} minute={match.minute} cards={liveCards(match)} />
        <button type="button" className="m-card-open" onClick={onOpenFull}>
          Open the full match ›
        </button>
      </div>
    </article>
  );
}

function MobileFilterSheet({
  filters,
  shown,
  total,
  sortKey,
  onSort,
  onClose,
}: {
  filters: MobileFilter[];
  shown: number;
  total: number;
  sortKey: SortKey;
  onSort: (k: SortKey) => void;
  onClose: () => void;
}) {
  const group = (g: MobileFilter["group"]) =>
    filters
      .filter((f) => f.group === g)
      .map((f) => (
        <label key={f.label} className="m-toggle">
          <span className="m-toggle-label">
            {f.label}
            {f.hint ? <small>{f.hint}</small> : null}
          </span>
          <input type="checkbox" checked={f.on} onChange={(e) => f.set(e.target.checked)} />
          <span className="m-switch" aria-hidden />
        </label>
      ));
  return (
    <div className="m-sheet" role="dialog" aria-label="Filters">
      <header className="m-sheet-head">
        <h3>Filters</h3>
        <button type="button" aria-label="Close filters" onClick={onClose}>
          ✕
        </button>
      </header>
      <div className="m-sheet-body">
        <div className="m-funnel">
          <span className="m-funnel-n">{shown}</span>
          <span className="m-funnel-of">
            <b>of {total} live matches</b>
            <br />
            make it through your filters
          </span>
        </div>
        <h5>Show only</h5>
        {group("show")}
        <h5>Hide</h5>
        {group("hide")}
        <h5>Sort by</h5>
        <div className="m-sort-chips">
          {MOBILE_SORTS.map((s) => (
            <button
              key={s.key}
              type="button"
              className={s.key === sortKey ? "on" : undefined}
              onClick={() => onSort(s.key)}
            >
              {s.label}
            </button>
          ))}
        </div>
      </div>
      <div className="m-sheet-cta">
        <button type="button" onClick={onClose}>
          Show {shown} {shown === 1 ? "match" : "matches"}
        </button>
      </div>
    </div>
  );
}

const MOBILE_NAV_ICONS: Record<MobileTab, ReactElement> = {
  live: (
    <svg viewBox="0 0 24 24" aria-hidden>
      <circle cx="12" cy="12" r="2.2" />
      <path d="M7.8 7.8a6 6 0 0 0 0 8.4M16.2 7.8a6 6 0 0 1 0 8.4M5 5a10 10 0 0 0 0 14M19 5a10 10 0 0 1 0 14" />
    </svg>
  ),
  signals: (
    <svg viewBox="0 0 24 24" aria-hidden>
      <path d="M13 3 5 13h6l-1 8 8-10h-6z" />
    </svg>
  ),
  pinned: (
    <svg viewBox="0 0 24 24" aria-hidden>
      <path d="m12 3.5 2.6 5.4 5.9.8-4.3 4.1 1 5.8L12 16.9l-5.2 2.7 1-5.8L3.5 9.7l5.9-.8z" />
    </svg>
  ),
};

function MobileBoard({
  display,
  liveTotal,
  favorites,
  toggleFav,
  sortKey,
  sortDir,
  onSort,
  filters,
  search,
  setSearch,
  alerts,
  oddsByMatch,
  goalFlashes,
  onOpenMatch,
  feed,
  presence,
  visitor,
  goalAlerts,
}: {
  display: LiveMatch[];
  liveTotal: number;
  favorites: Set<string>;
  toggleFav: (id: string, e: MouseEvent) => void;
  sortKey: SortKey;
  sortDir: SortDir;
  onSort: (k: SortKey) => void;
  filters: MobileFilter[];
  search: string;
  setSearch: (next: string) => void;
  alerts: RecentAlert[][];
  oddsByMatch: Map<string, OddsFlat | null | undefined>;
  goalFlashes: Record<string, GoalFlash>;
  onOpenMatch: (id: string) => void;
  feed: { state: string; copy: { label: string; title: string; body: string } };
  presence: Presence | null;
  visitor: string;
  goalAlerts: ReturnType<typeof useGoalAlerts>;
}) {
  const [tab, setTab] = useState<MobileTab>("live");
  const [lens, setLens] = useState<MobileLens>("signals");
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [sheetOpen, setSheetOpen] = useState(false);
  const [searchOpen, setSearchOpen] = useState(search.length > 0);

  const rows = tab === "pinned" ? display.filter((m) => favorites.has(m.match_id)) : display;
  const pinnedCount = display.filter((m) => favorites.has(m.match_id)).length;
  const activeFilters = filters.filter((f) => f.on).length;
  const now = Date.now();
  const flashOf = (id: string) => {
    const flash = goalFlashes[id];
    return flash && flash.until > now ? flash : null;
  };
  const lead = alerts[0];
  const leadLine = lead ? [...lead].sort((a, b) => (Date.parse(b.created_at) || 0) - (Date.parse(a.created_at) || 0))[0] : null;

  const selectTab = (next: MobileTab) => {
    setTab(next);
    window.scrollTo({ top: 0 });
  };

  return (
    <div className="m-shell">
      <header className="m-top">
        <img className="m-mark" src={kalchasMark} alt="" width={28} height={28} />
        <span className="m-brand">Kalchas</span>
        <span className={`m-feed is-${feed.state}`}>
          <i />
          {feed.copy.label}
        </span>
        <span className="m-top-gap" />
        {presence && presence.count > 0 ? (
          <span className="m-here">{presence.count} here</span>
        ) : null}
        <ThemeToggle />
        <a
          className="m-join"
          href={TELEGRAM_FREE_JOIN_URL}
          target="_blank"
          rel="noreferrer"
          onClick={() => logJoinClick(visitor)}
        >
          Join alerts
        </a>
      </header>

      {feed.state !== "live" ? (
        <section className="feed-state m-feed-state" aria-live="polite">
          <span className="feed-dot" />
          <div>
            <strong>{feed.copy.title}</strong>
            <p>{feed.copy.body}</p>
          </div>
        </section>
      ) : null}

      {tab === "live" || tab === "pinned" ? (
        <>
          {tab === "live" && lead && leadLine ? (
            <button type="button" className="m-signal-strip" onClick={() => selectTab("signals")}>
              <span className="m-signal-kicker">● Signal</span>
              <span className="m-signal-text">
                <b>
                  {lead[0].home_team || "Home"} v {lead[0].away_team || "Away"}
                </b>{" "}
                · {STRATEGY_CARD[leadLine.strategy] || leadLine.strategy} {fmtAlertValue(leadLine)}
                {agoText(leadLine.created_at) ? ` · ${agoText(leadLine.created_at)}` : ""}
              </span>
              <span className="m-signal-more">{alerts.length} ›</span>
            </button>
          ) : null}

          <div className="m-sticky">
            <div className="m-controls">
              <div className="m-lens" role="tablist" aria-label="Columns">
                {(["signals", "stats", "odds"] as const).map((l) => (
                  <button
                    key={l}
                    type="button"
                    role="tab"
                    aria-selected={lens === l}
                    className={lens === l ? "on" : undefined}
                    onClick={() => setLens(l)}
                  >
                    {l === "signals" ? "Signals" : l === "stats" ? "Stats" : "Odds"}
                  </button>
                ))}
              </div>
              <button type="button" className="m-icon-btn" aria-label="Filters" onClick={() => setSheetOpen(true)}>
                <svg viewBox="0 0 24 24" aria-hidden>
                  <path d="M4 5h16l-6 7.5V19l-4-2v-4.5z" />
                </svg>
                {activeFilters ? <span className="m-badge">{activeFilters}</span> : null}
              </button>
              <button
                type="button"
                className={`m-icon-btn${searchOpen || search ? " is-on" : ""}`}
                aria-label="Search team or league"
                onClick={() => {
                  if (searchOpen && search) setSearch("");
                  setSearchOpen((o) => !o);
                }}
              >
                <svg viewBox="0 0 24 24" aria-hidden>
                  <circle cx="11" cy="11" r="6" />
                  <path d="m20 20-4.2-4.2" />
                </svg>
              </button>
            </div>
            {searchOpen ? (
              <div className="m-search">
                <input
                  type="search"
                  value={search}
                  autoFocus
                  onChange={(e) => setSearch(e.target.value)}
                  placeholder="Team or league"
                  aria-label="Search team or league"
                />
              </div>
            ) : null}
            <MobileLensHead lens={lens} sortKey={sortKey} sortDir={sortDir} onSort={onSort} />
          </div>

          <div className="m-board">
            {(tab === "live" || tab === "pinned") && pinnedCount > 0 ? (
              <div className="m-pin-cap">
                ★ Pinned · {pinnedCount} <em>stay on top while live</em>
                <GoalAlertToggle
                  state={goalAlerts.state}
                  onEnable={() => void goalAlerts.enable()}
                  onDisable={() => void goalAlerts.disable()}
                />
              </div>
            ) : null}
            {rows.map((m, idx) => {
              const fav = favorites.has(m.match_id);
              const favLast = fav && !favorites.has(rows[idx + 1]?.match_id ?? "");
              const flash = flashOf(m.match_id);
              return m.match_id === expandedId ? (
                <MobileCard
                  key={m.match_id}
                  match={m}
                  fav={fav}
                  flash={flash}
                  onToggleFav={(e) => toggleFav(m.match_id, e)}
                  onCollapse={() => setExpandedId(null)}
                  onOpenFull={() => onOpenMatch(m.match_id)}
                />
              ) : (
                <MobileRow
                  key={m.match_id}
                  match={m}
                  lens={lens}
                  fav={fav}
                  favLast={favLast}
                  flash={flash}
                  onOpen={() => setExpandedId(m.match_id)}
                />
              );
            })}
            {rows.length === 0 ? (
              <p className="m-empty">
                {tab === "pinned"
                  ? "Nothing pinned. Open a match and tap ☆ to keep it on top."
                  : liveTotal === 0
                    ? "No live matches are currently available."
                    : "No matches satisfy the selected filters."}
              </p>
            ) : null}
          </div>
        </>
      ) : null}

      {tab === "signals" ? (
        <section className="m-panel">
          <h2 className="m-panel-title">Recent signals</h2>
          {alerts.length ? (
            <div className="signal-list m-signal-list">
              {alerts.map((group) => (
                <SignalRow
                  key={group[0].match_id}
                  alerts={group}
                  onOpen={onOpenMatch}
                  liveOdds={oddsByMatch.get(group[0].match_id)}
                />
              ))}
            </div>
          ) : (
            <p className="m-empty">
              No signals yet. Triggered strategies appear here as matches develop.
            </p>
          )}
        </section>
      ) : null}

      <SiteFooter />

      <nav className="m-nav" aria-label="Board sections">
        {(
          [
            ["live", "Live", display.length],
            ["signals", "Signals", alerts.length],
            ["pinned", "Pinned", pinnedCount],
          ] as const
        ).map(([key, label, count]) => (
          <button
            key={key}
            type="button"
            className={tab === key ? "on" : ""}
            aria-current={tab === key ? "page" : undefined}
            onClick={() => selectTab(key)}
          >
            {MOBILE_NAV_ICONS[key]}
            <span>
              {label}
              {count ? <span className="m-nav-n">{count}</span> : null}
            </span>
          </button>
        ))}
        <a className="m-nav-link is-picks" href="/today" onClick={() => logVisitEvent("wl_tab")}>
          <SpyglassIcon size={20} />
          <span>Picks</span>
        </a>
      </nav>

      {sheetOpen ? (
        <MobileFilterSheet
          filters={filters}
          shown={display.length}
          total={liveTotal}
          sortKey={sortKey}
          onSort={onSort}
          onClose={() => setSheetOpen(false)}
        />
      ) : null}
    </div>
  );
}

export function App() {
  const isPhone = useMediaQuery(PHONE_QUERY);
  const [matches, setMatches] = useState<LiveMatch[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [updatedAt, setUpdatedAt] = useState<Date | null>(null);
  const [feedStatus, setFeedStatus] = useState<FeedStatus | null>(null);
  const [recentAlerts, setRecentAlerts] = useState<RecentAlert[]>([]);
  const [favorites, setFavorites] = useState<Set<string>>(() => loadFavorites());
  const goalAlerts = useGoalAlerts(favorites);
  const [sortKey, setSortKey] = useState<SortKey>("kscore");
  const [sortDir, setSortDir] = useState<SortDir>("desc");
  const [search, setSearch] = useState("");
  const [triggeredOnly, setTriggeredOnly] = useState(false);
  const [pinnedOnly, setPinnedOnly] = useState(false);
  const [hideHalfTimers, setHideHalfTimers] = useState(true);
  const [hideStatless, setHideStatless] = useState(true);
  const [hideTslgUnder10, setHideTslgUnder10] = useState(true);
  const [sweetSpotOnly, setSweetSpotOnly] = useState(false);
  const [sweetSpot, setSweetSpot] = useState<SweetSpot>(DEFAULT_SWEET_SPOT);
  const [presets, setPresets] = useState<FilterPreset[]>(() => {
    try {
      return parsePresets(localStorage.getItem(PRESETS_KEY));
    } catch {
      return [];
    }
  });
  /** The filter open in the editor: a preset id, "new", or none. */
  const [editingFilter, setEditingFilter] = useState<string | null>(null);
  useEffect(() => {
    try {
      localStorage.setItem(PRESETS_KEY, JSON.stringify(presets));
    } catch {
      // Private mode or a full store: the filters still work until reload.
    }
  }, [presets]);
  const togglePreset = (id: string, on: boolean) =>
    setPresets((prev) => prev.map((p) => (p.id === id ? { ...p, on } : p)));
  const savePreset = (preset: FilterPreset) => {
    setPresets((prev) =>
      prev.some((p) => p.id === preset.id)
        ? prev.map((p) => (p.id === preset.id ? preset : p))
        : [...prev, preset],
    );
    setEditingFilter(null);
  };
  const deletePreset = (id: string) => {
    setPresets((prev) => prev.filter((p) => p.id !== id));
    setEditingFilter(null);
  };
  const [xgMargin, setXgMargin] = useState(0);
  const [presence, setPresence] = useState<Presence | null>(null);
  const [visitor] = useState<string>(() => visitorId());
  const [selectedId, setSelectedId] = useState<string | null>(() => {
    const id = new URLSearchParams(window.location.search).get("match");
    return id && id.trim() ? id.trim() : null;
  });
  const [goalFlashes, setGoalFlashes] = useState<Record<string, GoalFlash>>(
    {},
  );
  const prevScoresRef = useRef<Map<string, string>>(new Map());
  // Read inside the poll without re-creating it: the open match panel and,
  // on the first poll only, where the visitor came from.
  const selectedIdRef = useRef<string | null>(selectedId);
  selectedIdRef.current = selectedId;
  const referrerSentRef = useRef(false);

  const load = useCallback(async () => {
    try {
      const res = await fetch(
        liveUrl(visitor, selectedIdRef.current, referrerSentRef.current ? "" : document.referrer),
      );
      referrerSentRef.current = true;
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const body = (await res.json()) as LiveResponse;
      const rows = Array.isArray(body.matches) ? body.matches : [];
      setMatches(rows);
      setRecentAlerts(body.recent_alerts || []);
      if (body.sweet_spot) setSweetSpot({ ...DEFAULT_SWEET_SPOT, ...body.sweet_spot });
      const margin = Number(body.board?.xg_margin);
      if (Number.isFinite(margin)) setXgMargin(margin);
      setPresence(body.presence || null);
      setError(null);
      setUpdatedAt(new Date());
      try {
        const statusRes = await fetch("/api/scanner-status");
        if (statusRes.ok) setFeedStatus((await statusRes.json()) as FeedStatus);
      } catch {
        // The live board remains usable when status telemetry is unavailable.
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load");
    }
  }, [visitor]);

  useEffect(() => {
    void load();
    const id = window.setInterval(() => void load(), POLL_MS);
    return () => window.clearInterval(id);
  }, [load]);

  useEffect(() => {
    const prev = prevScoresRef.current;
    const nextPrev = new Map<string, string>();
    const now = Date.now();
    const added: GoalFlash[] = [];
    for (const match of matches) {
      const old = prev.get(match.match_id);
      nextPrev.set(match.match_id, match.score);
      const found = detectGoalFlash(old, match.score);
      if (!found) continue;
      added.push({
        matchId: match.match_id,
        until: now + GOAL_HOLD_MS,
        ...found,
      });
    }
    prevScoresRef.current = nextPrev;
    if (!added.length) return;
    setGoalFlashes((cur) => {
      const next = { ...cur };
      for (const flash of added) next[flash.matchId] = flash;
      return next;
    });
  }, [matches]);

  useEffect(() => {
    const times = Object.values(goalFlashes).map((flash) => flash.until);
    if (!times.length) return;
    const delay = Math.max(0, Math.min(...times) - Date.now());
    const id = window.setTimeout(() => {
      setGoalFlashes((cur) => {
        const now = Date.now();
        let changed = false;
        const next = { ...cur };
        for (const key of Object.keys(next)) {
          if (next[key].until <= now) {
            delete next[key];
            changed = true;
          }
        }
        return changed ? next : cur;
      });
    }, delay);
    return () => window.clearTimeout(id);
  }, [goalFlashes]);

  const onSort = (key: SortKey) => {
    if (key === sortKey) {
      setSortDir((d) => (d === "asc" ? "desc" : "asc"));
    } else {
      setSortKey(key);
      setSortDir(
        key === "league" || key === "match" || key === "odds" ? "asc" : "desc",
      );
    }
  };

  /** The board after the built-in checkboxes and search, before own filters and sorting. */
  const boardBase = useMemo(() => {
    let base = matches;
    const query = search.trim().toLowerCase();
    if (query) {
      base = base.filter(
        (m) =>
          m.home_team.toLowerCase().includes(query) ||
          m.away_team.toLowerCase().includes(query) ||
          (m.league || "").toLowerCase().includes(query),
      );
    }
    if (triggeredOnly) {
      base = base.filter((m) => Boolean(m.active_strategies?.length));
    }
    if (pinnedOnly) {
      base = base.filter((m) => favorites.has(m.match_id));
    }
    base = base.filter(
      (m) => !FINISHED_STATUS.has((m.status_short || "").toUpperCase()),
    );
    if (hideHalfTimers) {
      base = base.filter((m) => (m.status_short || "").toUpperCase() !== "HT");
    }
    if (hideStatless) {
      base = base.filter((m) => !isMatchStatless(m));
    }
    if (hideTslgUnder10) {
      const now = Date.now();
      base = base.filter((m) => {
        const flash = goalFlashes[m.match_id];
        if (flash && flash.until > now) return true;
        const mins = minTslg(m);
        return mins === Number.POSITIVE_INFINITY || mins >= TSLG_COOLDOWN;
      });
    }
    if (sweetSpotOnly) {
      base = base.filter((m) => inSweetSpot(m, sweetSpot));
    }
    return base;
  }, [
    matches,
    search,
    triggeredOnly,
    pinnedOnly,
    hideHalfTimers,
    hideStatless,
    favorites,
    hideTslgUnder10,
    sweetSpotOnly,
    sweetSpot,
    goalFlashes,
  ]);

  const display = useMemo(() => {
    let base = boardBase;
    const ownFilters = presets.filter((p) => p.on && p.conditions.length);
    if (ownFilters.length) {
      base = base.filter((m) => {
        const row = filterRow(m);
        return ownFilters.every((p) => meetsPreset(row, p));
      });
    }
    return [...base].sort((a, b) => {
      const af = favorites.has(a.match_id) ? 1 : 0;
      const bf = favorites.has(b.match_id) ? 1 : 0;
      if (af !== bf) return bf - af;
      return compareMatches(a, b, sortKey, sortDir);
    });
  }, [boardBase, presets, favorites, sortKey, sortDir]);

  /**
   * For the filter editor: of the matches the board would show without the filter
   * being edited, how many pass its draft conditions. Matches what Save shows.
   */
  const countPassing = useCallback(
    (conditions: Condition[]): [number, number] => {
      const others = presets.filter((p) => p.on && p.conditions.length && p.id !== editingFilter);
      const draft: FilterPreset = { id: "draft", name: "", on: true, conditions };
      const rows = boardBase.map(filterRow).filter((row) => others.every((p) => meetsPreset(row, p)));
      return [rows.filter((row) => meetsPreset(row, draft)).length, rows.length];
    },
    [boardBase, presets, editingFilter],
  );

  // The open match: a live one from the feed (even when the board's filters
  // hide it), or, for a signal card whose match has finished and left the
  // feed, a starting point built from that signal. The panel then loads the
  // full match from /api/match/{id}/panel, which keeps finished matches.
  // The stand-in is keyed on plain values, not the polled arrays: the panel
  // refetches whenever its match object changes, and a new object on every
  // poll would cancel that fetch before it lands.
  const liveSelected = selectedId
    ? (matches.find((m) => m.match_id === selectedId) ?? null)
    : null;
  const alertSelected =
    selectedId && !liveSelected
      ? (recentAlerts.find((a) => a.match_id === selectedId) ?? null)
      : null;
  const stubId = alertSelected?.match_id ?? null;
  const stubHome = alertSelected?.home_team || "Home";
  const stubAway = alertSelected?.away_team || "Away";
  const stubMinute = alertSelected
    ? (alertSelected.current_minute ?? alertSelected.minute)
    : 0;
  const stubScore = alertSelected?.current_score || alertSelected?.score || "";
  const stubStatus = alertSelected?.current_status ?? null;
  const stubSelected = useMemo<OverlayMatch | null>(
    () =>
      stubId
        ? {
            match_id: stubId,
            home_team: stubHome,
            away_team: stubAway,
            minute: stubMinute,
            score: stubScore,
            status_short: stubStatus,
          }
        : null,
    [stubId, stubHome, stubAway, stubMinute, stubScore, stubStatus],
  );
  const selected: OverlayMatch | null = liveSelected ?? stubSelected;
  const pinnedCount = display.filter((m) => favorites.has(m.match_id)).length;
  const displayedAlerts = groupRecentAlerts(recentAlerts);
  const oddsByMatch = useMemo(() => {
    const map = new Map<string, OddsFlat | null | undefined>();
    for (const match of matches) map.set(match.match_id, match.odds);
    return map;
  }, [matches]);

  const reportedState =
    feedStatus?.state ??
    (error && matches.length === 0 ? "paused" : matches.length > 0 ? "live" : "starting");
  // A populated board means data is arriving even when the socket is down.
  const feedState =
    reportedState === "idle" && matches.length > 0 ? "live" : reportedState;
  const feed = {
    state: feedState,
    copy: FEED_COPY[feedState] ?? FEED_COPY.starting,
  };

  const toggleFav = (id: string, e: MouseEvent) => {
    e.stopPropagation();
    setFavorites((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      saveFavorites(next);
      return next;
    });
  };

  if (isPhone) {
    const liveTotal = matches.filter(
      (m) => !FINISHED_STATUS.has((m.status_short || "").toUpperCase()),
    ).length;
    return (
      <>
        <MobileBoard
          display={display}
          liveTotal={liveTotal}
          favorites={favorites}
          toggleFav={toggleFav}
          sortKey={sortKey}
          sortDir={sortDir}
          onSort={onSort}
          filters={[
            { label: "Triggered", hint: "A signal has fired on this match", group: "show", on: triggeredOnly, set: setTriggeredOnly },
            { label: "Pinned", hint: "Your starred matches", group: "show", on: pinnedOnly, set: setPinnedOnly },
            { label: "Sweet spot", hint: "Inside the alert windows", group: "show", on: sweetSpotOnly, set: setSweetSpotOnly },
            { label: "Halftimers", group: "hide", on: hideHalfTimers, set: setHideHalfTimers },
            { label: "Statless", hint: "No live stats from the provider", group: "hide", on: hideStatless, set: setHideStatless },
            { label: `TSLG under ${TSLG_COOLDOWN}′`, hint: "Alerts stay quiet after a goal", group: "hide", on: hideTslgUnder10, set: setHideTslgUnder10 },
            ...presets.map((p) => ({
              label: p.name,
              hint: presetSummary(p),
              group: "show" as const,
              on: p.on,
              set: (next: boolean) => togglePreset(p.id, next),
            })),
          ]}
          search={search}
          setSearch={setSearch}
          alerts={displayedAlerts}
          oddsByMatch={oddsByMatch}
          goalFlashes={goalFlashes}
          onOpenMatch={setSelectedId}
          goalAlerts={goalAlerts}
          feed={feed}
          presence={presence}
          visitor={visitor}
        />
        {selected ? (
          <MatchOverlay match={selected} onClose={() => setSelectedId(null)} />
        ) : null}
      </>
    );
  }

  return (
    <XgMarginContext.Provider value={xgMargin}>
      <div className="shell">
      <ThemeToggle className="theme-corner" />
      <header className="hero">
        <div className="hero-left">
          <BrandIdentity>
            <div className="hero-joins">
              <a
                className="hero-telegram"
                href={TELEGRAM_FREE_JOIN_URL}
                target="_blank"
                rel="noreferrer"
                onClick={() => logJoinClick(visitor)}
              >
                Get the signals on Telegram
                <span className="tg-line">
                  Free, every signal Mon–Thu
                  <TelegramIcon />
                </span>
              </a>
              <span className="hero-sep" aria-hidden />
              <WatchlistButton />
            </div>
          </BrandIdentity>
          <div className="hero-filters">
            <label className="filter-check">
              <input
                type="checkbox"
                checked={triggeredOnly}
                onChange={(event) => setTriggeredOnly(event.target.checked)}
              />
              Triggered
            </label>
            <label className="filter-check">
              <input
                type="checkbox"
                checked={pinnedOnly}
                onChange={(event) => setPinnedOnly(event.target.checked)}
              />
              Pinned
            </label>
            <label className="filter-check">
              <input
                type="checkbox"
                checked={hideHalfTimers}
                onChange={(event) => setHideHalfTimers(event.target.checked)}
              />
              Hide halftimers
            </label>
            <label className="filter-check">
              <input
                type="checkbox"
                checked={hideStatless}
                onChange={(event) => setHideStatless(event.target.checked)}
              />
              Hide statless
            </label>
            <label className="filter-check">
              <input
                type="checkbox"
                checked={hideTslgUnder10}
                onChange={(e) => setHideTslgUnder10(e.target.checked)}
              />
              Hide TSLG &lt; {TSLG_COOLDOWN}&apos;
            </label>
            <label className="filter-check">
              <input
                type="checkbox"
                checked={sweetSpotOnly}
                onChange={(e) => setSweetSpotOnly(e.target.checked)}
              />
              Sweet spot
            </label>
            <CustomFilterChips
              presets={presets}
              onToggle={togglePreset}
              onEdit={(id) => setEditingFilter((cur) => (cur === id ? null : id))}
              onNew={() => setEditingFilter((cur) => (cur === "new" ? null : "new"))}
              editingId={editingFilter}
            />
            <BoardSearch
              value={search}
              onChange={setSearch}
              locked={selected != null}
            />
            {editingFilter ? (
              <CustomFilterEditor
                key={editingFilter}
                preset={presets.find((p) => p.id === editingFilter) ?? null}
                countPassing={countPassing}
                onSave={savePreset}
                onDelete={deletePreset}
                onClose={() => setEditingFilter(null)}
              />
            ) : null}
          </div>
        </div>

        <aside className="signals" aria-label="Recent signals">
          <div className="signals-head">
            <span className="section-kicker">Recent signals</span>
            <div className="signals-status">
              <span className="signals-updated">
                {error
                  ? "reconnecting"
                  : updatedAt
                    ? `Updated ${updatedAt.toLocaleTimeString([], {
                        hour: "2-digit",
                        minute: "2-digit",
                        hour12: false,
                      })}`
                    : "Updating"}
              </span>
              <span className={`feed-chip is-${feed.state}`}>
                <span className="feed-dot" />
                {feed.copy.label}
              </span>
            </div>
          </div>
          {displayedAlerts.length ? (
            <div className="signal-list">
              {displayedAlerts.map((alerts) => (
                <SignalRow
                  key={alerts[0].match_id}
                  alerts={alerts}
                  onOpen={setSelectedId}
                  liveOdds={oddsByMatch.get(alerts[0].match_id)}
                />
              ))}
            </div>
          ) : (
            <p className="panel-note">
              No signals yet. Triggered strategies appear here as matches
              develop.
            </p>
          )}
        </aside>
      </header>

      {feed.state !== "live" ? (
        <section className="feed-state" aria-live="polite">
          <span className="feed-dot" />
          <div>
            <strong>{feed.copy.title}</strong>
            <p>{feed.copy.body}</p>
          </div>
        </section>
      ) : null}

      <div className="board-wrap">
        <table className="board">
          <thead>
            <tr>
              <th className="col-fav" aria-label="Favorite" />
              <SortTh
                label="League"
                sortKey="league"
                activeKey={sortKey}
                dir={sortDir}
                onSort={onSort}
                className="col-league"
              />
              <SortTh
                label="Score"
                sortKey="score"
                activeKey={sortKey}
                dir={sortDir}
                onSort={onSort}
                className="col-score"
              />
              <SortTh
                label="Match"
                sortKey="match"
                activeKey={sortKey}
                dir={sortDir}
                onSort={onSort}
                className="col-match"
              />
              <SortTh
                label="Time"
                sortKey="minute"
                activeKey={sortKey}
                dir={sortDir}
                onSort={onSort}
                className="col-time"
              />
              <SortTh
                label="Odds"
                sortKey="odds"
                activeKey={sortKey}
                dir={sortDir}
                onSort={onSort}
                className="col-odds"
                hintTitle="Odds"
                hintBody="KO is the frozen kickoff 1X2. Live is the in-play 1X2. Empty means the provider has no book for that match."
              />
              <SortTh
                label="K·idx"
                sortKey="kscore"
                activeKey={sortKey}
                dir={sortDir}
                onSort={onSort}
                className="col-k col-strat col-tone-k"
                hintTitle="K Index"
                hintBody="Rises only with a team's shooting (0 until it shoots), read as the % chance it scores in the next 20 minutes, before the half ends. The first 10' need an extraordinary start. 40+ is a picked match."
                hoverTone="k"
              />
              {STRAT_COLS.map((c) => (
                <SortTh
                  key={c.key}
                  label={c.label}
                  sortKey={c.key as SortKey}
                  activeKey={sortKey}
                  dir={sortDir}
                  onSort={onSort}
                  className={`col-strat col-tone-${c.tone}`}
                  hintTitle={c.name}
                  hintBody={c.tip}
                  hoverTone={c.tone}
                />
              ))}
              <SortTh
                label="TSLG"
                sortKey="tslg"
                activeKey={sortKey}
                dir={sortDir}
                onSort={onSort}
                className="col-tslg col-strat col-tone-tslg"
                hintTitle="TSLG"
                hintBody="Minutes since that team last scored. Alerts stay quiet for 10 minutes after a goal."
                hoverTone="tslg"
              />
              {STAT_COLS.map((c, index) => (
                <SortTh
                  key={c.key}
                  label={c.label}
                  sortKey={c.key as SortKey}
                  activeKey={sortKey}
                  dir={sortDir}
                  onSort={onSort}
                  className={`col-stat${index === 0 ? " col-stat-start" : ""}`}
                />
              ))}
            </tr>
          </thead>
          <tbody>
            {pinnedCount > 0 ? (
              <tr className="pin-cap">
                <td colSpan={22}>
                  <span className="pin-cap-label">
                    ★ Pinned · {pinnedCount} <em>stay on top while live</em>
                    <GoalAlertToggle
                      state={goalAlerts.state}
                      onEnable={() => void goalAlerts.enable()}
                      onDisable={() => void goalAlerts.disable()}
                    />
                  </span>
                </td>
              </tr>
            ) : null}
            {display.map((m, idx) => {
              const fav = favorites.has(m.match_id);
              // Pinned rows sort first, so the last one closes the shelf.
              const favLast = fav && !favorites.has(display[idx + 1]?.match_id ?? "");
              const hot = Boolean(m.active_strategies?.length);
              const zebra = idx % 2 === 0 ? "row-a" : "row-b";
              const flash = goalFlashes[m.match_id];
              const celebrating = Boolean(flash && flash.until > Date.now());
              return (
                <tr
                  key={m.match_id}
                  className={[
                    zebra,
                    hot ? "row-hot" : "",
                    selectedId === m.match_id ? "row-sel" : "",
                    fav ? "row-fav" : "",
                    favLast ? "row-fav-last" : "",
                    celebrating ? "row-goal" : "",
                  ]
                    .filter(Boolean)
                    .join(" ")}
                  tabIndex={0}
                  onClick={() =>
                    setSelectedId((id) =>
                      id === m.match_id ? null : m.match_id,
                    )
                  }
                  onKeyDown={(e) => {
                    // Keys on the star or a pick mark inside the row stay theirs.
                    if (e.target !== e.currentTarget) return;
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      setSelectedId((id) =>
                        id === m.match_id ? null : m.match_id,
                      );
                    }
                  }}
                >
                  <td className="col-fav">
                    <button
                      type="button"
                      className={`star${fav ? " on" : ""}`}
                      title="Favorite"
                      onClick={(e) => toggleFav(m.match_id, e)}
                    >
                      {fav ? "★" : "☆"}
                    </button>
                  </td>
                  <LeagueCell
                    league={m.league}
                    countryCode={m.country_code}
                    countryLogo={m.country_logo}
                    rating={m.league_rating}
                  />
                  <ScoreCell score={m.score} flash={celebrating ? flash : null} />
                  <td className="col-match">
                    <TeamStack
                      match={m}
                      scorer={celebrating ? flash?.side : null}
                    />
                  </td>
                  <TimeCell match={m} sweetSpot={sweetSpot} />
                  <OddsCell odds={m.odds} />
                  <KCell match={m} />
                  {STRAT_COLS.map((c) => (
                    <StratCell
                      key={c.key}
                      match={m}
                      block={stratBlock(m, c.key)}
                      col={c}
                    />
                  ))}
                  <TslgCell match={m} />
                  {STAT_COLS.map((c, index) => (
                    <StatCell
                      key={c.key}
                      statKey={c.key}
                      line={m.stat_lines?.[c.key]}
                      start={index === 0}
                    />
                  ))}
                </tr>
              );
            })}
            {display.length === 0 ? (
              <tr className="empty-row">
                <td colSpan={22}>
                  {matches.length === 0
                    ? "No live matches are currently available."
                    : "No matches satisfy the selected filters."}
                </td>
              </tr>
            ) : null}
          </tbody>
        </table>
      </div>

      <SiteFooter />

      {selected ? (
        <MatchOverlay
          match={selected}
          onClose={() => setSelectedId(null)}
        />
      ) : null}
      <PresenceTile presence={presence} />
      </div>
    </XgMarginContext.Provider>
  );
}
