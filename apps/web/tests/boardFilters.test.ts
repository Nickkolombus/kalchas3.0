// Run with: npm test (in apps/web)
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  describeCondition,
  meetsCondition,
  meetsPreset,
  parsePresets,
  whoFor,
  type FilterRow,
} from "../src/boardFilters.ts";

const row: FilterRow = {
  minute: 64,
  k: 47,
  sides: {
    goals: { home: 1, away: 3 },
    da: { home: 115, away: 25 },
    pos: { home: 50, away: 50 },
    tslg: { home: 14, away: 17 },
    fbar: { home: null, away: null },
  },
};

test("match-wide fields ignore whose", () => {
  assert.ok(meetsCondition(row, { field: "minute", who: "home", op: "gte", value: 60 }));
  assert.ok(!meetsCondition(row, { field: "minute", who: "home", op: "lte", value: 60 }));
  assert.ok(meetsCondition(row, { field: "k", who: "either", op: "gte", value: 47 }));
});

test("either, both, home, away", () => {
  assert.ok(meetsCondition(row, { field: "da", who: "either", op: "gte", value: 100 }));
  assert.ok(!meetsCondition(row, { field: "da", who: "both", op: "gte", value: 100 }));
  assert.ok(meetsCondition(row, { field: "da", who: "home", op: "gte", value: 100 }));
  assert.ok(!meetsCondition(row, { field: "da", who: "away", op: "gte", value: 100 }));
});

test("total and gap", () => {
  assert.ok(meetsCondition(row, { field: "goals", who: "total", op: "gte", value: 4 }));
  assert.ok(meetsCondition(row, { field: "goals", who: "gap", op: "gte", value: 2 }));
  assert.ok(!meetsCondition(row, { field: "goals", who: "gap", op: "lte", value: 0 }));
  assert.ok(meetsCondition(row, { field: "da", who: "gap", op: "gte", value: 90 }));
  assert.ok(meetsCondition(row, { field: "pos", who: "gap", op: "lte", value: 0 }));
});

test("a missing number fails rather than counting as zero", () => {
  assert.ok(!meetsCondition(row, { field: "fbar", who: "either", op: "lte", value: 5 }));
  assert.ok(!meetsCondition(row, { field: "xg", who: "either", op: "lte", value: 5 }));
});

test("a preset needs every condition", () => {
  const conditions = [
    { field: "minute" as const, who: "either" as const, op: "gte" as const, value: 60 },
    { field: "da" as const, who: "gap" as const, op: "gte" as const, value: 50 },
  ];
  assert.ok(meetsPreset(row, { id: "a", name: "x", on: true, conditions }));
  assert.ok(
    !meetsPreset(row, {
      id: "a",
      name: "x",
      on: true,
      conditions: [...conditions, { field: "goals", who: "total", op: "lte", value: 1 }],
    }),
  );
  assert.ok(meetsPreset(row, { id: "b", name: "empty", on: true, conditions: [] }));
});

test("whoFor keeps a valid choice", () => {
  assert.equal(whoFor("pos", "total"), "either");
  assert.equal(whoFor("da", "gap"), "gap");
  assert.equal(whoFor("tslg", "gap"), "either");
});

test("describeCondition reads in plain words", () => {
  assert.equal(
    describeCondition({ field: "da", who: "either", op: "gte", value: 10 }),
    "Dangerous attacks · either team · at least 10",
  );
  assert.equal(describeCondition({ field: "minute", who: "either", op: "lte", value: 30 }), "Minute at most 30");
});

test("parsePresets drops broken entries", () => {
  assert.deepEqual(parsePresets(null), []);
  assert.deepEqual(parsePresets("not json"), []);
  const raw = JSON.stringify([
    { id: "1", name: "Late", on: true, conditions: [{ field: "minute", who: "either", op: "gte", value: 70 }, { field: "nope", who: "either", op: "gte", value: 1 }] },
    { name: "no id" },
  ]);
  assert.deepEqual(parsePresets(raw), [
    { id: "1", name: "Late", on: true, conditions: [{ field: "minute", who: "either", op: "gte", value: 70 }] },
  ]);
});
