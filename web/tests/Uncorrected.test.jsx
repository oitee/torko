import React from "react";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { MemoryRouter } from "react-router-dom";
import Uncorrected, { originalLabel } from "../components/Uncorrected.jsx";
import SpeechRow from "../components/SpeechRow.jsx";
import DebateHead from "../pages/debate/DebateHead.jsx";

afterEach(cleanup);

describe("Uncorrected", () => {
  it("shows the sign only for the uncorrected text", () => {
    render(<Uncorrected item={{ source: "uncorrected" }} />);
    expect(screen.getByText("Uncorrected")).toBeTruthy();
    cleanup();
    render(<Uncorrected item={{ source: "html" }} />);
    expect(screen.queryByText("Uncorrected")).toBeNull();
  });

  it("names the PDF in the link to the original of the uncorrected text", () => {
    expect(originalLabel({ source: "uncorrected" })).toBe("Read the uncorrected PDF on sansad.in");
    expect(originalLabel({ source: "html" })).toBe("Read the original on sansad.in");
    expect(originalLabel(undefined)).toBe("Read the original on sansad.in");
  });

  it("marks a speech of the uncorrected text in a list", () => {
    render(
      <MemoryRouter>
        <SpeechRow speech={{ id: 1, date: "2026-11-30", debate: "A bill", source: "uncorrected" }} />
      </MemoryRouter>
    );
    expect(screen.getByText("Uncorrected")).toBeTruthy();
  });

  it("marks a debate of the uncorrected text and links to its PDF", () => {
    render(
      <MemoryRouter>
        <DebateHead
          debate={{ id: 9, title: "A bill", term: 18, session: 8, date: "2026-11-30", kind_label: "Bill",
                    source: "uncorrected", source_url: "https://sansad.in/getFile/x#page=4" }}
        />
      </MemoryRouter>
    );
    expect(screen.getByText("Uncorrected")).toBeTruthy();
    expect(screen.getByText(/The corrected text comes one to three months later/)).toBeTruthy();
    const link = screen.getByText("Read the uncorrected PDF on sansad.in").closest("a");
    expect(link.getAttribute("href")).toBe("https://sansad.in/getFile/x#page=4");
  });
});
