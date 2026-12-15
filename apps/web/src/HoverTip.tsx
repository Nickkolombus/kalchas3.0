import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";

const HOVER_SHOW_DELAY_MS = 420;

export type HoverScale = { min: number; max: number };

export function hoverLead(
  home?: { value?: number | null; triggered?: boolean },
  away?: { value?: number | null; triggered?: boolean },
): { home: boolean; away: boolean } {
  if (home?.triggered || away?.triggered) {
    return { home: Boolean(home?.triggered), away: Boolean(away?.triggered) };
  }
  const hv = home?.value;
  const av = away?.value;
  if (hv == null || av == null || Number.isNaN(hv) || Number.isNaN(av) || hv === av) {
    return { home: false, away: false };
  }
  return { home: hv > av, away: av > hv };
}

const PHI_INK_FULL = [242, 235, 224] as const;
const PHI_INK_FLOOR = [138, 132, 122] as const;

export function phiInk(value: number | undefined | null): string | undefined {
  const n = Number(value);
  if (!Number.isFinite(n)) return undefined;
  const t = Math.max(0, Math.min(50, n)) / 50;
  const rgb = PHI_INK_FULL.map((hi, i) =>
    Math.round(PHI_INK_FLOOR[i] + (hi - PHI_INK_FLOOR[i]) * t),
  );
  return `rgb(${rgb[0]}, ${rgb[1]}, ${rgb[2]})`;
}

export function hoverBarPct(
  value: number | undefined | null,
  scale?: HoverScale,
): number | null {
  if (scale == null || value == null || Number.isNaN(value)) return null;
  const span = scale.max - scale.min;
  if (span <= 0) return null;
  return Math.min(100, Math.max(0, ((value - scale.min) / span) * 100));
}

export type WindowBlock = {
  start?: number | null;
  end?: number | null;
  sot?: { home?: number; away?: number };
  sofft?: { home?: number; away?: number };
  da?: { home?: number; away?: number };
  corners?: { home?: number; away?: number };
};

export function windowLabel(
  block: WindowBlock | null | undefined,
  span: 5 | 10,
): string {
  if (!block) return "";
  const start = Number(block.start);
  const end = Number(block.end);
  if (Number.isFinite(start) && Number.isFinite(end)) {
    return `Last ${span} mins (${start}′-${end}′)`;
  }
  return `Last ${span} mins`;
}

export function windowRecipe(
  block: WindowBlock | null | undefined,
  side: "home" | "away",
): string {
  if (!block) return "";
  const n = (key: "sot" | "sofft" | "da" | "corners") => {
    const value = Number(block[key]?.[side] ?? 0);
    return Number.isFinite(value) ? value : 0;
  };
  return `${n("sot")} SOT · ${n("sofft")} SOFF · ${n("da")} DA · ${n("corners")} CRN`;
}

function HoverRow({
  name,
  value,
  lead,
  pct,
  note,
}: {
  name: string;
  value: string;
  lead?: boolean;
  pct?: number | null;
  note?: string;
}) {
  return (
    <div className="hover-team">
      <div className="hover-row">
        <span className={`hover-dot${lead ? " is-lead" : ""}`} />
        <span className="hover-row-name">{name}</span>
        <span className="hover-row-val">{value}</span>
        {pct != null ? (
          <div className="hover-mini" aria-hidden>
            <i style={{ width: `${pct}%` }} />
          </div>
        ) : null}
      </div>
      {note ? <div className="hover-recipe">{note}</div> : null}
    </div>
  );
}

export function HoverLedger({
  tip,
  homeName,
  awayName,
  homeValue,
  awayValue,
  homeLead,
  awayLead,
  homePct,
  awayPct,
  extra,
  homeNote,
  awayNote,
  windowHeading,
}: {
  tip: string;
  homeName: string;
  awayName: string;
  homeValue: string;
  awayValue: string;
  homeLead?: boolean;
  awayLead?: boolean;
  homePct?: number | null;
  awayPct?: number | null;
  extra?: ReactNode;
  homeNote?: string;
  awayNote?: string;
  windowHeading?: string;
}) {
  return (
    <>
      <p>{tip}</p>
      {extra}
      <div className="hover-ledger">
        <HoverRow
          name={homeName}
          value={homeValue}
          lead={homeLead}
          pct={homePct}
          note={homeNote}
        />
        <HoverRow
          name={awayName}
          value={awayValue}
          lead={awayLead}
          pct={awayPct}
          note={awayNote}
        />
      </div>
      {windowHeading ? <div className="hover-window">{windowHeading}</div> : null}
    </>
  );
}

export function HoverTip({
  title,
  body,
  children,
  cardClass,
  anchorClass,
  tapToOpen,
}: {
  title?: string;
  body: ReactNode;
  children: ReactNode;
  cardClass?: string;
  anchorClass?: string;
  /** A tap (phones have no hover) opens or shuts the card at once, and the
   * tap goes no further, so a row or card under it does not open too. */
  tapToOpen?: boolean;
}) {
  const anchorRef = useRef<HTMLDivElement>(null);
  const cardRef = useRef<HTMLDivElement>(null);
  const timerRef = useRef<number | null>(null);
  const [open, setOpen] = useState(false);
  const [coords, setCoords] = useState({ top: 0, left: 0 });
  const [placed, setPlaced] = useState(false);

  const clearTimer = useCallback(() => {
    if (timerRef.current != null) {
      window.clearTimeout(timerRef.current);
      timerRef.current = null;
    }
  }, []);

  const place = useCallback(() => {
    const anchor = anchorRef.current;
    const card = cardRef.current;
    if (!anchor || !card) return;
    const rect = anchor.getBoundingClientRect();
    const cardRect = card.getBoundingClientRect();
    const gap = 10;
    const pad = 8;
    let left = rect.left + rect.width / 2 - cardRect.width / 2;
    left = Math.min(Math.max(pad, left), window.innerWidth - cardRect.width - pad);
    let top = rect.top - cardRect.height - gap;
    if (top < pad) top = rect.bottom + gap;
    setCoords({ top, left });
    setPlaced(true);
  }, []);

  useLayoutEffect(() => {
    if (!open) {
      setPlaced(false);
      return;
    }
    place();
    const card = cardRef.current;
    if (!card || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => place());
    observer.observe(card);
    return () => observer.disconnect();
  }, [open, place, title, cardClass]);

  useEffect(() => () => clearTimer(), [clearTimer]);

  // A card must never outlive the pointer. `mouseleave` alone misses the
  // cases that left cards stuck until a reload: the live board re-sorting a
  // row out from under the cursor, scrolling, or the window losing focus.
  useEffect(() => {
    if (!open) return;
    const close = () => {
      clearTimer();
      setOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") close();
    };
    const onPointer = (event: PointerEvent) => {
      const anchor = anchorRef.current;
      if (!anchor || !anchor.isConnected) return close();
      const box = anchor.getBoundingClientRect();
      const inside =
        event.clientX >= box.left &&
        event.clientX <= box.right &&
        event.clientY >= box.top &&
        event.clientY <= box.bottom;
      if (!inside) close();
    };
    const onHidden = () => {
      if (document.visibilityState === "hidden") close();
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("scroll", close, { capture: true, passive: true });
    window.addEventListener("resize", close);
    window.addEventListener("blur", close);
    document.addEventListener("pointermove", onPointer, { passive: true });
    document.addEventListener("pointerdown", onPointer);
    document.addEventListener("visibilitychange", onHidden);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("scroll", close, { capture: true });
      window.removeEventListener("resize", close);
      window.removeEventListener("blur", close);
      document.removeEventListener("pointermove", onPointer);
      document.removeEventListener("pointerdown", onPointer);
      document.removeEventListener("visibilitychange", onHidden);
    };
  }, [open, clearTimer]);

  /** Over a mark that has a card of its own (data-hover-stop) inside this
   * anchor: that inner card shows, this one stays shut. */
  const overInnerMark = (target: EventTarget | null) => {
    const stop = (target as HTMLElement | null)?.closest?.("[data-hover-stop]");
    const anchor = anchorRef.current;
    return Boolean(stop && anchor && stop !== anchor && anchor.contains(stop));
  };

  return (
    <div
      className={`hover-anchor${anchorClass ? ` ${anchorClass}` : ""}`}
      ref={anchorRef}
      onMouseEnter={(event) => {
        if (overInnerMark(event.target)) return;
        clearTimer();
        timerRef.current = window.setTimeout(() => {
          timerRef.current = null;
          setOpen(true);
        }, HOVER_SHOW_DELAY_MS);
      }}
      onMouseOver={(event) => {
        if (!overInnerMark(event.target)) return;
        clearTimer();
        setOpen(false);
      }}
      onMouseLeave={() => {
        clearTimer();
        setOpen(false);
      }}
      onClick={
        tapToOpen
          ? (event) => {
              event.stopPropagation();
              clearTimer();
              setOpen((was) => !was);
            }
          : undefined
      }
    >
      {children}
      {open
        ? createPortal(
            <div
              ref={cardRef}
              className={`hover-card${placed ? " is-in" : ""}${cardClass ? ` ${cardClass}` : ""}`}
              role="tooltip"
              style={{
                top: coords.top,
                left: coords.left,
                visibility: placed ? "visible" : "hidden",
              }}
            >
              {title ? <div className="hover-title">{title}</div> : null}
              <div className="hover-body">{body}</div>
            </div>,
            document.body,
          )
        : null}
    </div>
  );
}
