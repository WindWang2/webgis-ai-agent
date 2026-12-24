import { describe, expect, it } from "vitest";
import { deriveParallelRows, rowsMatchingBrushes } from "./chart-core";
import type { ChartData } from "@/lib/types";

function fixture(): ChartData {
  return {
    type: "parallel_coordinates",
    title: "NUTS-2",
    data: [],
    series: [
      { name: "GDP", data: [
        { name: "BE10", value: 120 }, { name: "DE11", value: 95 }, { name: "FR10", value: 105 },
      ] },
      { name: "Unemployment", data: [
        { name: "BE10", value: 5.5 }, { name: "DE11", value: 3.1 }, { name: "FR10", value: 7.2 },
      ] },
    ],
  } as ChartData;
}

describe("parallel coordinates derivation (qa-rep5 Case-25)", () => {
  it("派生行集与轴域——tidy 透视为 name+values", () => {
    const { axes, rows, domains } = deriveParallelRows(fixture());
    expect(axes).toEqual(["GDP", "Unemployment"]);
    expect(rows).toHaveLength(3);
    expect(domains["GDP"]).toEqual([95, 120]);
    const be = rows.find((r) => r.name === "BE10");
    expect(be?.values["Unemployment"]).toBe(5.5);
  });

  it("缺轴值行被剔除（不虚构跨轴连续）", () => {
    const chart = fixture();
    chart.series![1].data = chart.series![1].data.slice(0, 2); // FR10 缺 Unemployment
    const { rows } = deriveParallelRows(chart);
    expect(rows).toHaveLength(2);
    expect(rows.find((r) => r.name === "FR10")).toBeUndefined();
  });

  it("刷选 AND 语义——多轴区间交集", () => {
    const { rows } = deriveParallelRows(fixture());
    // GDP ≥ 100：BE10(120)/FR10(105)
    expect(rowsMatchingBrushes(rows, { GDP: [100, 130] }).sort()).toEqual(["BE10", "FR10"]);
    // GDP ≥ 100 AND Unemployment ≤ 6：仅 BE10
    expect(rowsMatchingBrushes(rows, { GDP: [100, 130], Unemployment: [0, 6] })).toEqual(["BE10"]);
    // 无刷选 = 全集
    expect(rowsMatchingBrushes(rows, {})).toHaveLength(3);
    // 空命中
    expect(rowsMatchingBrushes(rows, { GDP: [200, 300] })).toEqual([]);
  });
});
