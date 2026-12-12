import { useState } from "react";
import {
  FIELDS,
  WHO_LABELS,
  describeCondition,
  fieldInfo,
  whoFor,
  type Condition,
  type FieldKey,
  type FilterPreset,
  type Op,
  type Who,
} from "./boardFilters";

/** A condition while it is being typed: the number stays text until saved. */
type DraftCondition = Omit<Condition, "value"> & { value: string };

const NEW_CONDITION: DraftCondition = { field: "da", who: "either", op: "gte", value: "10" };

function toDraft(c: Condition): DraftCondition {
  return { ...c, value: String(c.value) };
}

function fromDraft(d: DraftCondition): Condition | null {
  const value = Number(d.value.replace(",", "."));
  if (d.value.trim() === "" || !Number.isFinite(value)) return null;
  return { field: d.field, who: d.who, op: d.op, value };
}

function newId(): string {
  return `f${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;
}

export function presetSummary(p: FilterPreset): string {
  return p.conditions.length ? p.conditions.map(describeCondition).join(" and ") : "No conditions yet";
}

function PencilIcon() {
  return (
    <svg width="11" height="11" viewBox="0 0 16 16" aria-hidden="true">
      <path
        d="M11.2 2.3l2.5 2.5-8.4 8.4-3.1.6.6-3.1z"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinejoin="round"
      />
    </svg>
  );
}

/** The saved filters as checkboxes in the filter bar, plus the button that makes a new one. */
export function CustomFilterChips({
  presets,
  onToggle,
  onEdit,
  onNew,
  editingId,
}: {
  presets: FilterPreset[];
  onToggle: (id: string, on: boolean) => void;
  onEdit: (id: string) => void;
  onNew: () => void;
  editingId: string | null;
}) {
  return (
    <>
      {presets.map((p) => (
        <span key={p.id} className={`cf-chip${editingId === p.id ? " is-editing" : ""}`}>
          <label className="filter-check" title={presetSummary(p)}>
            <input type="checkbox" checked={p.on} onChange={(e) => onToggle(p.id, e.target.checked)} />
            {p.name}
          </label>
          <button type="button" className="cf-edit" aria-label={`Edit ${p.name}`} onClick={() => onEdit(p.id)}>
            <PencilIcon />
          </button>
        </span>
      ))}
      <button type="button" className="cf-add" onClick={onNew} aria-expanded={editingId === "new"}>
        + Own filter
      </button>
    </>
  );
}

/** Edit one filter: a name and lines of "stat · whose · at least/at most · number". */
export function CustomFilterEditor({
  preset,
  countPassing,
  onSave,
  onDelete,
  onClose,
}: {
  preset: FilterPreset | null;
  /** [pass, of]: how many of the matches the board would otherwise show pass these conditions. */
  countPassing: (conditions: Condition[]) => [number, number];
  onSave: (preset: FilterPreset) => void;
  onDelete: (id: string) => void;
  onClose: () => void;
}) {
  const [name, setName] = useState(preset?.name ?? "");
  const [rows, setRows] = useState<DraftCondition[]>(
    preset?.conditions.length ? preset.conditions.map(toDraft) : [NEW_CONDITION],
  );

  const conditions = rows.map(fromDraft).filter((c): c is Condition => c != null);
  const [pass, live] = countPassing(conditions);
  const canSave = name.trim() !== "" && conditions.length > 0;

  const update = (i: number, patch: Partial<DraftCondition>) =>
    setRows((prev) =>
      prev.map((r, j) => {
        if (j !== i) return r;
        const next = { ...r, ...patch };
        return { ...next, who: whoFor(next.field, next.who) };
      }),
    );

  const save = () => {
    if (!canSave) return;
    onSave({ id: preset?.id ?? newId(), name: name.trim(), on: true, conditions });
  };

  return (
    <div className="cf-editor" role="group" aria-label={preset ? `Edit ${preset.name}` : "New filter"}>
      <div className="cf-editor-head">
        <input
          className="search-input cf-name"
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder="Name it, e.g. Late pressure"
          aria-label="Filter name"
          maxLength={32}
          autoFocus
        />
        <span className="cf-hint">Show only matches where all of these are true:</span>
      </div>
      <ol className="cf-rows">
        {rows.map((r, i) => {
          const f = fieldInfo(r.field);
          return (
            <li key={i} className="cf-row">
              <select
                value={r.field}
                onChange={(e) => update(i, { field: e.target.value as FieldKey })}
                aria-label="Column"
              >
                {FIELDS.map((opt) => (
                  <option key={opt.key} value={opt.key}>
                    {opt.column === opt.label ? opt.label : `${opt.column} · ${opt.label}`}
                  </option>
                ))}
              </select>
              {f.who ? (
                <select value={r.who} onChange={(e) => update(i, { who: e.target.value as Who })} aria-label="Whose">
                  {f.who.map((w) => (
                    <option key={w} value={w}>
                      {WHO_LABELS[w]}
                    </option>
                  ))}
                </select>
              ) : null}
              <select value={r.op} onChange={(e) => update(i, { op: e.target.value as Op })} aria-label="Compare">
                <option value="gte">at least</option>
                <option value="lte">at most</option>
              </select>
              <input
                className={`cf-num${fromDraft(r) ? "" : " is-bad"}`}
                inputMode="decimal"
                value={r.value}
                onChange={(e) => update(i, { value: e.target.value })}
                aria-label="Number"
                onKeyDown={(e) => {
                  if (e.key === "Enter") save();
                }}
              />
              <button
                type="button"
                className="cf-remove"
                aria-label="Remove this condition"
                onClick={() => setRows((prev) => prev.filter((_, j) => j !== i))}
                disabled={rows.length === 1}
              >
                ×
              </button>
            </li>
          );
        })}
      </ol>
      <button type="button" className="cf-more" onClick={() => setRows((prev) => [...prev, { ...NEW_CONDITION }])}>
        + Add a condition
      </button>
      <div className="cf-foot">
        <span className="cf-count">
          <b>{pass}</b> of the {live} {live === 1 ? "match" : "matches"} on your board {pass === 1 ? "passes" : "pass"} right now
        </span>
        {preset ? (
          <button type="button" className="cf-delete" onClick={() => onDelete(preset.id)}>
            Delete
          </button>
        ) : null}
        <button type="button" className="ghost" onClick={onClose}>
          Cancel
        </button>
        <button type="button" className="cf-save" onClick={save} disabled={!canSave}>
          Save and show
        </button>
      </div>
    </div>
  );
}
