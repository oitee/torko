import React from "react";
import "./Uncorrected.css";

// The sign of a debate, a speech or a quote from the uncorrected text of sansad.in.
// sansad.in publishes the uncorrected text the day after a sitting. The corrected text comes one to three months
// later, and Torko then replaces the uncorrected text. The API sends source = "uncorrected" for such an item.
export const UNCORRECTED_NOTE =
  "Uncorrected text. sansad.in publishes it the day after the sitting, as PDF files. The corrected text comes one to three months later, and Torko then replaces this text. The names of some speakers can be missing.";

export function isUncorrected(item) {
  return Boolean(item) && item.source === "uncorrected";
}

// The text of the link to the original: the PDF for the uncorrected text, the debate page for the corrected text.
export function originalLabel(item) {
  return isUncorrected(item) ? "Read the uncorrected PDF on sansad.in" : "Read the original on sansad.in";
}

export default function Uncorrected({ item }) {
  if (!isUncorrected(item)) {
    return null;
  }
  return (
    <span className="uncorrected" title={UNCORRECTED_NOTE}>
      Uncorrected
    </span>
  );
}
