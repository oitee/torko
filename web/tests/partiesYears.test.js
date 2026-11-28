import { describe, expect, it } from "vitest";
import { yearsText } from "../pages/parties.jsx";

describe("yearsText", () => {
  it("names the first year with a speech of any party, and no last year", () => {
    const parties = [
      { first: "2004-06-02", last: "2026-08-12" },
      { first: "1999-10-20", last: "2019-05-01" },
      { first: null, last: null },
    ];
    expect(yearsText(parties)).toBe("since 1999");
  });

  it("gives an empty text when no party has a date", () => {
    expect(yearsText([{ first: null }])).toBe("");
    expect(yearsText([])).toBe("");
  });
});
