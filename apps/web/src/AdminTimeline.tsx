import { useState, type KeyboardEvent } from "react";
import { Card, Legend, fmtInt, hideTip, showTip, tip, useWidth, type TipRow } from "./AdminKit";

export type TimelinePost = {
  at: string;
  bucket: number;
  kind: "alert" | "recap" | "parlay";
  label: string;
  channels: string[];
  /** Went somewhere new people can see it (free channels, X, recaps). */
  public: boolean;
  /** Visitors who opened this post's own tagged link. */
  clicks: number;
  after: number;
  before: number;
};

export type ChannelReach = {
  channel: string;
  public: boolean;
  posts: number;
  /** Visitors who opened any of this channel's tagged links. */
  clicks: number;
  avg_after: number;
  avg_before: number;
};

export type VisitorTimeline = {
  bucket_minutes: number;
  reach_minutes: number;
  buckets: { start: string; new: number; returning: number }[];
  posts: TimelinePost[];
  by_channel: ChannelReach[];
};

/** A stretch of time the visit log below is narrowed to. */
export type TimePick = { from: number; to: number; label: string };

const M = { t: 22, r: 10, b: 24, l: 38 };
const HEIGHT = 210;
const MARK_GAP = 14;
const TIP_POSTS = 8;

function clock(iso: string | number, zone: string): string {
  return new Date(iso).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: zone });
}

function dayLabel(iso: string, zone: string, withMonth = false): string {
  return new Date(iso).toLocaleDateString("en-GB", {
    weekday: "short",
    day: "numeric",
    ...(withMonth ? { month: "short" } : {}),
    timeZone: zone,
  });
}

function localHour(iso: string, zone: string): number {
  return Number(new Date(iso).toLocaleString("en-GB", { hour: "2-digit", hourCycle: "h23", timeZone: zone }));
}

function onKey(action: () => void) {
  return (event: KeyboardEvent) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      action();
    }
  };
}

/**
 * Arrivals in short bars with every post marked above its bar, so a post that
 * brought people in sits right over the bump it caused. Clicking a bar or a
 * post narrows the visit log to that stretch.
 */
export function ArrivalsTimeline({
  data,
  posts,
  zone,
  picked,
  onPick,
}: {
  data: VisitorTimeline;
  /** The posts to mark (the card may hide paid-only ones). */
  posts: TimelinePost[];
  zone: string;
  picked: TimePick | null;
  onPick: (pick: TimePick) => void;
}) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const { buckets } = data;
  const n = buckets.length;
  const iw = width - M.l - M.r;
  const ih = HEIGHT - M.t - M.b;
  const max = Math.max(1, ...buckets.map((b) => b.new + b.returning));
  const step = max <= 10 ? 2 : max <= 50 ? 10 : max <= 200 ? 20 : 100;
  const top = Math.ceil(max / step) * step;
  const bw = iw / Math.max(1, n);
  const gap = Math.min(4, bw * 0.25);
  const base = M.t + ih;
  const H = (v: number) => (v / top) * ih;
  const sizeMs = data.bucket_minutes * 60_000;
  const edge = (i: number) => (i < n ? Date.parse(buckets[i].start) : Date.parse(buckets[n - 1].start) + sizeMs);
  const byBucket = new Map<number, TimelinePost[]>();
  for (const post of posts) byBucket.set(post.bucket, [...(byBucket.get(post.bucket) ?? []), post]);
  // Markers closer than MARK_GAP px merge into one, so a busy month stays
  // readable; the tooltip still lists every post in the group.
  const marks: { first: number; last: number; list: TimelinePost[] }[] = [];
  for (const i of [...byBucket.keys()].sort((a, b) => a - b)) {
    const prev = marks[marks.length - 1];
    if (prev && (i - prev.first) * bw < MARK_GAP) {
      prev.last = i;
      prev.list.push(...byBucket.get(i)!);
    } else marks.push({ first: i, last: i, list: [...byBucket.get(i)!] });
  }
  const markX = (m: { first: number; last: number }) => M.l + ((m.first + m.last + 1) / 2) * bw;
  // Short bars get a clock label every few bars; long ones name each day once
  // (every other day when the days get crowded).
  const labels: (string | null)[] = buckets.map(() => null);
  if (data.bucket_minutes <= 60) {
    const every = Math.ceil(n / Math.max(2, Math.floor(iw / 52)));
    buckets.forEach((b, i) => {
      if (i % every === 0) labels[i] = clock(b.start, zone);
    });
  } else {
    const midnights = buckets.flatMap((b, i) => (localHour(b.start, zone) === 0 ? [i] : []));
    const skip = Math.ceil(midnights.length / Math.max(2, Math.floor(iw / 64)));
    midnights.forEach((i, k) => {
      if (k % skip === 0) labels[i] = dayLabel(buckets[i].start, zone);
    });
  }
  const barPick = (i: number, last = i): TimePick => ({
    from: edge(i),
    to: edge(last + 1),
    label:
      `${dayLabel(buckets[i].start, zone, true)}, ${clock(edge(i), zone)}–` +
      (last === i || localHour(buckets[i].start, zone) <= localHour(buckets[last].start, zone)
        ? clock(edge(last + 1), zone)
        : `${dayLabel(buckets[last].start, zone, true)}, ${clock(edge(last + 1), zone)}`),
  });
  const postRows = (list: TimelinePost[]): TipRow[] => {
    const withDay = list.length > 1 && data.bucket_minutes > 60;
    const rows: TipRow[] = list.slice(0, TIP_POSTS).map((p) => {
      const when = `${withDay ? `${dayLabel(p.at, zone)} ` : ""}${clock(p.at, zone)}`;
      return [`${when}  ${p.label}`, `${p.clicks} · ${p.after} / ${p.before}`];
    });
    if (list.length > TIP_POSTS) rows.push([`and ${list.length - TIP_POSTS} more`, "click to see visits"]);
    return rows;
  };

  return (
    <div ref={ref} className="kit-chart vis-timeline">
      <svg width={width} height={HEIGHT} role="img" aria-label="Visitors arriving over time, with posts marked">
        {[0, 0.5, 1].map((g) => (
          <g key={g}>
            <line x1={M.l} x2={width - M.r} y1={base - g * ih} y2={base - g * ih} stroke="var(--grid)" />
            <text x={M.l - 8} y={base - g * ih + 3.5} textAnchor="end">
              {Math.round(top * g)}
            </text>
          </g>
        ))}
        {buckets.map((b, i) => {
          const x = M.l + i * bw + gap / 2;
          const w = Math.max(1, bw - gap);
          const ha = H(b.new);
          const hb = H(b.returning);
          const on = picked != null && edge(i) === picked.from && edge(i + 1) === picked.to;
          const here = byBucket.get(i) ?? [];
          const pick = barPick(i);
          const rows: TipRow[] = [
            ["Arrived", fmtInt(b.new + b.returning)],
            ["New", fmtInt(b.new)],
            ["Returning", fmtInt(b.returning)],
          ];
          if (here.length) rows.push(["Posts in this bar", fmtInt(here.length)]);
          return (
            <g
              key={b.start}
              className="vis-tl-bar"
              role="button"
              tabIndex={0}
              aria-label={`${pick.label}: ${b.new + b.returning} arrived. Show these visits`}
              opacity={picked && !on ? 0.45 : 1}
              onClick={() => onPick(pick)}
              onKeyDown={onKey(() => onPick(pick))}
              {...tip(pick.label, rows)}
            >
              <rect x={M.l + i * bw} y={M.t} width={bw} height={ih} fill="transparent" />
              {b.new ? <rect x={x} y={base - ha} width={w} height={ha} fill="var(--s1)" /> : null}
              {b.returning ? <rect x={x} y={base - ha - hb} width={w} height={hb} fill="var(--s2)" /> : null}
              {on ? <rect x={M.l + i * bw} y={M.t} width={bw} height={ih} fill="none" stroke="var(--border-2)" /> : null}
            </g>
          );
        })}
        {marks.map((m, k) => {
          const { list } = m;
          const cx = markX(m);
          const next = marks[k + 1];
          const roomy = !next || markX(next) - cx >= 26;
          const title = list.length === 1 ? "Post" : `${list.length} posts`;
          const pick = barPick(m.first, m.last);
          return (
            <g
              key={`post-${m.first}`}
              className="vis-tl-post"
              role="button"
              tabIndex={0}
              aria-label={`${title}, ${pick.label}: ${list.map((p) => p.label).join(", ")}`}
              onClick={() => onPick(pick)}
              onKeyDown={onKey(() => onPick(pick))}
              onMouseMove={(event) =>
                showTip(`${title} · clicked · arrived ${data.reach_minutes} min after / before`, postRows(list), event.clientX, event.clientY)
              }
              onMouseLeave={hideTip}
            >
              <line x1={cx} x2={cx} y1={M.t - 4} y2={base} stroke="var(--s3)" strokeOpacity="0.35" strokeDasharray="2 3" />
              <path d={`M${cx - 5},${M.t - 14}h10l-5,7z`} fill="var(--s3)" />
              {list.length > 1 && roomy ? (
                <text x={cx + 7} y={M.t - 8} className="vis-tl-count">
                  {list.length}
                </text>
              ) : null}
            </g>
          );
        })}
        {buckets.map((b, i) =>
          labels[i] ? (
            <text key={`l-${b.start}`} x={M.l + i * bw + bw / 2} y={HEIGHT - 6} textAnchor="middle">
              {labels[i]}
            </text>
          ) : null,
        )}
      </svg>
    </div>
  );
}

function avg(value: number): string {
  return value.toFixed(1);
}

/**
 * The timeline card: the chart, then two plain answers. "Does posting on a
 * channel bring people in?" compares arrivals in the half hour after a post
 * with the half hour before it, averaged per channel. "Which posts?" lists the
 * biggest jumps.
 */
export function TimelineCard({
  data,
  zone,
  picked,
  onPick,
}: {
  data: VisitorTimeline;
  zone: string;
  picked: TimePick | null;
  onPick: (pick: TimePick) => void;
}) {
  const [paid, setPaid] = useState(false);
  const reach = data.reach_minutes;
  const shown = paid ? data.posts : data.posts.filter((p) => p.public);
  const hidden = data.posts.length - shown.length;
  // Clicks are exact, so they rank first; the jump in arrivals breaks ties.
  const best = shown
    .filter((p) => p.clicks > 0 || p.after > p.before)
    .sort(
      (a, b) =>
        b.clicks - a.clicks ||
        b.after - b.before - (a.after - a.before) ||
        Date.parse(b.at) - Date.parse(a.at),
    )
    .slice(0, 5);
  const width = data.bucket_minutes >= 60 ? `${data.bucket_minutes / 60}-hour` : `${data.bucket_minutes}-minute`;
  return (
    <Card
      title="Arrivals and posts"
      sub={`People arriving per ${width} bar · ▼ marks a post · click a bar to see its visits`}
      right={
        <>
          <Legend
            items={[
              { label: "New", color: "var(--s1)" },
              { label: "Returning", color: "var(--s2)" },
              { label: "Post", color: "var(--s3)" },
            ]}
          />
          <label className="kit-toggle">
            <input type="checkbox" checked={paid} onChange={(event) => setPaid(event.target.checked)} />
            Paid-only posts too
          </label>
        </>
      }
    >
      <p className="vis-tl-answer">
        {shown.length ? (
          <>
            <b>{fmtInt(shown.length)}</b> {paid ? "" : "public "}post{shown.length === 1 ? "" : "s"} marked
            {hidden ? ` · ${fmtInt(hidden)} paid-only post${hidden === 1 ? "" : "s"} hidden` : ""}.
          </>
        ) : data.posts.length ? (
          <>
            No public posts this period · {fmtInt(hidden)} paid-only post{hidden === 1 ? "" : "s"} hidden.
          </>
        ) : (
          "No posts this period."
        )}
      </p>
      <ArrivalsTimeline data={data} posts={shown} zone={zone} picked={picked} onPick={onPick} />
      {data.by_channel.length ? (
        <div className="kit-grid-2 vis-tl-tables">
          <div className="kit-table-wrap">
            <table className="kit-table">
              <thead>
                <tr>
                  <th>Does posting bring people in?</th>
                  <th className="r">Posts</th>
                  <th className="r">Clicks</th>
                  <th className="r">After</th>
                  <th className="r">Before</th>
                </tr>
              </thead>
              <tbody>
                {data.by_channel.map((c) => (
                  <tr key={c.channel} className={c.public ? "" : "is-muted"}>
                    <td>
                      {c.channel}
                      {c.public ? null : <small>reaches existing subscribers</small>}
                    </td>
                    <td className="r kit-num">{fmtInt(c.posts)}</td>
                    <td className="r kit-num">{fmtInt(c.clicks)}</td>
                    <td className={`r kit-num${c.avg_after > c.avg_before ? " is-up" : ""}`}>{avg(c.avg_after)}</td>
                    <td className="r kit-num">{avg(c.avg_before)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="vis-tl-foot">
              Clicks: visitors who opened one of the channel's links (tagged from 5 Dec 2026). After and
              before: average visitors arriving in the {reach} min around each post; posts close together share
              the same arrivals.
            </p>
          </div>
          <div className="kit-table-wrap">
            <table className="kit-table">
              <thead>
                <tr>
                  <th>Posts that brought people in</th>
                  <th className="r">Clicks</th>
                  <th className="r">After</th>
                  <th className="r">Before</th>
                </tr>
              </thead>
              <tbody>
                {best.length ? (
                  best.map((p) => {
                    const from = Date.parse(p.at);
                    const pick: TimePick = {
                      from,
                      to: from + reach * 60_000,
                      label: `in the ${reach} min after ${p.label} (${dayLabel(p.at, zone, true)}, ${clock(p.at, zone)})`,
                    };
                    const on = picked?.from === pick.from && picked?.to === pick.to;
                    return (
                      <tr
                        key={`${p.at}-${p.label}`}
                        className={`vis-tl-row${on ? " is-on" : ""}`}
                        tabIndex={0}
                        aria-label={`Show visits ${pick.label}`}
                        onClick={() => onPick(pick)}
                        onKeyDown={onKey(() => onPick(pick))}
                      >
                        <td>
                          {p.label}
                          <small>
                            {dayLabel(p.at, zone, true)}, {clock(p.at, zone)} ·{" "}
                            {p.channels.length ? p.channels.join(", ") : "all channels"}
                          </small>
                        </td>
                        <td className="r kit-num">{fmtInt(p.clicks)}</td>
                        <td className="r kit-num">{fmtInt(p.after)}</td>
                        <td className="r kit-num">{fmtInt(p.before)}</td>
                      </tr>
                    );
                  })
                ) : (
                  <tr>
                    <td colSpan={4} className="kit-empty-cell">
                      No {paid ? "" : "public "}post was clicked or followed by more arrivals than the half hour
                      before it.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      ) : null}
    </Card>
  );
}
