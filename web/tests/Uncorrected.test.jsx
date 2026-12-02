import React from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { MemoryRouter } from "react-router-dom";
import Uncorrected, { originalLabel, UNCORRECTED_NOTE } from "../components/Uncorrected.jsx";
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
    expect(originalLabel({ source: "uncorrected" })).toBe("Read the PDF on sansad.in");
    expect(originalLabel({ source: "html" })).toBe("Read the original on sansad.in");
    expect(originalLabel(undefined)).toBe("Read the original on sansad.in");
  });

  it("shows the line of text on hover, on focus and on a click, and hides it again", () => {
    const { container } = render(<Uncorrected item={{ source: "uncorrected" }} />);
    const sign = container.querySelector(".uncorrected");
    const icon = screen.getByRole("button");
    expect(screen.queryByText(UNCORRECTED_NOTE)).toBeNull();
    fireEvent.mouseEnter(sign);
    expect(screen.getByRole("tooltip").textContent).toBe(UNCORRECTED_NOTE);
    fireEvent.mouseLeave(sign);
    expect(screen.queryByRole("tooltip")).toBeNull();
    fireEvent.focus(icon);
    expect(screen.getByRole("tooltip")).toBeTruthy();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("tooltip")).toBeNull();
    fireEvent.click(icon);
    expect(screen.getByRole("tooltip")).toBeTruthy();
    fireEvent.pointerDown(document.body);
    expect(screen.queryByRole("tooltip")).toBeNull();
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
    expect(screen.queryByText(UNCORRECTED_NOTE)).toBeNull();   // no line of text on the page itself
    const link = screen.getByText("Read the PDF on sansad.in").closest("a");
    expect(link.getAttribute("href")).toBe("https://sansad.in/getFile/x#page=4");
  });
});
