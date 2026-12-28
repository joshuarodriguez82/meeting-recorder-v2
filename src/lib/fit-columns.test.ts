import { describe, expect, it } from "vitest";
import { fitColumns, steadyWidth, type Column } from "./fit-columns";

const column = (id: string, more: Partial<Column<object>> = {}): Column<object> =>
  ({ id, header: id, cell: () => id, ...more });
const columns = [
  column("name", { isRowHeader: true, minWidth: 200 }),
  column("date", { minWidth: 150, rank: 1 }),
  column("client"),
  column("project"),
  column("progress", { minWidth: 160, rank: 2 }),
  column("actions", { width: 80 }),
];
const at = (width: number | null) => {
  const { shown, moved } = fitColumns(columns, width);
  return [shown.map((c) => c.id).join(" "), moved.map((c) => c.id).join(" ")];
};

it("does not take the room of a scrollbar that went away", () => {
  expect(steadyWidth(null, 632)).toBe(632);
  expect(steadyWidth(632, 617)).toBe(617);
  expect(steadyWidth(617, 632)).toBe(617);
  // A window made wider bit by bit gets there.
  expect([620, 630, 640].reduce(steadyWidth, 617)).toBe(617);
  expect([620, 630, 640, 650].reduce(steadyWidth, 617)).toBe(650);
});

describe("the columns of a table", () => {
  it("are all there when they fit, and before the width is known", () => {
    expect(at(830)).toEqual(["name date client project progress actions", ""]);
    expect(at(null)[1]).toBe("");
  });

  it("move under the name one at a time, the least important first", () => {
    expect(at(829)).toEqual(["name date client progress actions", "project"]);
    expect(at(709)).toEqual(["name date progress actions", "client project"]);
    expect(at(589)).toEqual(["name progress actions", "date client project"]);
  });

  it("keep the name and the actions, however narrow", () => {
    expect(at(1)).toEqual(["name actions", "date client project progress"]);
    expect(fitColumns(columns, 240).shown[0].minWidth).toBe(160);
    expect(fitColumns(columns, 1).shown[0].minWidth).toBe(120);
    expect(fitColumns(columns, 280).shown[0].minWidth).toBe(200);
  });
});
