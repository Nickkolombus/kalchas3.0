import type { MouseEvent } from "react";
import { HoverTip } from "./HoverTip";

/** A Comeback alert on this match (slot 8), as the board row carries it. */
export type ComebackMark = {
  side: "home" | "away" | string;
  minute: number;
  score?: string | null;
  /** The favourite's % chance to avoid defeat when it fired. */
  chance?: number | null;
  favourite_kickoff?: number | null;
  /** The leader's live price when it fired: the lay price. */
  leader_live?: number | null;
};

function goals(score: string | null | undefined): [number, number] | null {
  const m = /^(\d+)\s*[-–]\s*(\d+)/.exec(score || "");
  return m ? [Number(m[1]), Number(m[2])] : null;
}

function price(value: number | null | undefined): string {
  return value == null ? "" : value.toFixed(2);
}

/** "↺ Comeback" next to the trailing favourite, once the Comeback rule fired.
 * It settles at full time on the result (a draw or better lands it), so the
 * board only says where it stands now; finished matches leave the board. */
export function ComebackTag({
  mark,
  side,
  score,
  homeTeam,
  awayTeam,
}: {
  mark?: ComebackMark | null;
  side: "home" | "away";
  score: string;
  homeTeam: string;
  awayTeam: string;
}) {
  if (!mark || mark.side !== side) return null;
  const fav = side === "home" ? homeTeam : awayTeam;
  const leader = side === "home" ? awayTeam : homeTeam;
  const now = goals(score);
  const diff = now ? (side === "home" ? now[0] - now[1] : now[1] - now[0]) : null;
  const level = diff != null && diff >= 0;
  const nowText =
    diff == null
      ? ""
      : diff > 0
        ? `Now: ${fav} lead ${score}.`
        : diff === 0
          ? `Now: level at ${score}. A draw or better lands it.`
          : `Now: ${fav} still behind, ${score}.`;
  const stop = (event: MouseEvent) => event.stopPropagation();
  return (
    <span className="pick-mark" data-hover-stop onClick={stop} onMouseDown={stop}>
      <HoverTip
        anchorClass="pick-anchor"
        cardClass="hover-card-pick hover-card-cb"
        body={
          <div className="pick-tip">
            <p className="pick-tip-k">Comeback ↺ · lay the leader</p>
            <p>
              <b>
                {fav}
                {mark.favourite_kickoff ? ` (${price(mark.favourite_kickoff)} at kick-off)` : ""} were
                one goal down at {mark.minute}'{mark.score ? `, ${mark.score}` : ""}, and on top.
              </b>{" "}
              {mark.leader_live ? `${leader} were ${price(mark.leader_live)} to win. ` : ""}
              {mark.chance != null
                ? `From the kick-off prices and the clock, ${fav} had about ${Math.round(mark.chance)}% to avoid defeat.`
                : ""}
            </p>
            {nowText ? <p className="pick-tip-now">{nowText}</p> : null}
            <p className="pick-tip-go">Settles at full time: a draw or a win for {fav} lands it.</p>
          </div>
        }
      >
        <span className={`pick-tag cb-tag${level ? " is-level" : ""}`}>↺ Comeback</span>
      </HoverTip>
    </span>
  );
}
