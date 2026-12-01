"""The three settings of the PDF path in .env. No other module reads these variables.

    TORKO_DAILY_SOURCE  html (the default when the line is absent) or pdf. With pdf, the daily job reads the
                        uncorrected PDF files of the new sitting days. With html, it reads no PDF.
    TORKO_PDF_FROM      a date, yyyy-mm-dd. The PDF path reads only the sitting days on or after it. It must be set
                        when TORKO_DAILY_SOURCE is pdf. The glyph table fits the PDFs from December 2025 on.
    TORKO_PDF_REVIEW    on (the default) or off. With on, each sitting waits at awaiting_review for a manual review.
                        With off, a sitting goes to the site when its paid stages are done.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class PdfConfig:
    source: str
    pdf_from: date | None
    review: bool

    @property
    def reads_pdf(self) -> bool:
        return self.source == "pdf"

    def describe(self) -> str:
        if not self.reads_pdf:
            return "mode html: the daily job reads no PDF"
        return (f"mode pdf: the daily job reads the uncorrected PDFs of the days from {self.pdf_from.isoformat()}, "
                f"review {'on' if self.review else 'off'}")


def load(env: dict | None = None) -> PdfConfig:
    """The settings from env (default: the environment). A wrong value raises ConfigError."""
    env = os.environ if env is None else env
    source = (env.get("TORKO_DAILY_SOURCE") or "html").strip().lower()
    if source not in ("html", "pdf"):
        raise ConfigError(f"TORKO_DAILY_SOURCE must be html or pdf, not {source!r}")
    raw_from = (env.get("TORKO_PDF_FROM") or "").strip()
    try:
        pdf_from = date.fromisoformat(raw_from) if raw_from else None
    except ValueError:
        raise ConfigError(f"TORKO_PDF_FROM must be a date as yyyy-mm-dd, not {raw_from!r}") from None
    if source == "pdf" and pdf_from is None:
        raise ConfigError("TORKO_PDF_FROM must be set when TORKO_DAILY_SOURCE is pdf")
    review = (env.get("TORKO_PDF_REVIEW") or "on").strip().lower()
    if review not in ("on", "off"):
        raise ConfigError(f"TORKO_PDF_REVIEW must be on or off, not {review!r}")
    return PdfConfig(source=source, pdf_from=pdf_from, review=review == "on")
