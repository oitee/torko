import React, { useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import "./Uncorrected.css";

// The sign of a debate or a speech from the uncorrected text of sansad.in: the word and a "?" icon.
// The API sends source = "uncorrected" for such an item. One line of text shows on hover, on focus and on a tap.
export const UNCORRECTED_NOTE = "This text is from the uncorrected debate on sansad.in.";

const EDGE = 16;   // the least space in px between the text and the edge of the window

export function isUncorrected(item) {
  return Boolean(item) && item.source === "uncorrected";
}

// The text of the link to the original: the PDF for the uncorrected text, the debate page for the corrected text.
export function originalLabel(item) {
  return isUncorrected(item) ? "Read the PDF on sansad.in" : "Read the original on sansad.in";
}

export default function Uncorrected({ item }) {
  const [open, setOpen] = useState(false);
  const [shift, setShift] = useState(0);
  const rootRef = useRef(null);
  const noteRef = useRef(null);
  const id = useId();

  // The text moves left when it would pass the right edge of the window.
  useLayoutEffect(() => {
    if (!open) {
      setShift(0);
      return;
    }
    const right = noteRef.current.getBoundingClientRect().right;
    setShift(Math.min(0, document.documentElement.clientWidth - EDGE - right));
  }, [open]);

  useEffect(() => {
    if (!open) return undefined;
    const onKey = (e) => e.key === "Escape" && setOpen(false);
    const onPointer = (e) => !rootRef.current?.contains(e.target) && setOpen(false);
    document.addEventListener("keydown", onKey);
    document.addEventListener("pointerdown", onPointer);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("pointerdown", onPointer);
    };
  }, [open]);

  if (!isUncorrected(item)) {
    return null;
  }

  const close = () => setOpen(false);

  return (
    <span ref={rootRef} className="uncorrected" onMouseEnter={() => setOpen(true)} onMouseLeave={close}>
      Uncorrected
      <button
        type="button"
        className="uncorrected__icon"
        aria-label="About the uncorrected text"
        aria-describedby={open ? id : undefined}
        onClick={() => setOpen(true)}
        onFocus={() => setOpen(true)}
        onBlur={close}
      >
        ?
      </button>
      {open && (
        <span ref={noteRef} id={id} role="tooltip" className="uncorrected__note" style={{ marginLeft: shift }}>
          {UNCORRECTED_NOTE}
        </span>
      )}
    </span>
  );
}
