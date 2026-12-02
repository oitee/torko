"""Read the uncorrected PDF of one Lok Sabha sitting day and split it into sections and speaker turns.

sansad.in publishes the uncorrected text of a sitting the day after it, as PDF files: one for each hour, and later
one "Full Day" PDF. The HTML debate pages come one to three months later. The package reads the Full Day PDF of a day,
or else its hourly PDFs in time order.

The modules that read the PDFs (no database access):
    files.py   the sansad.in file list of a sitting, the rule that a sitting is complete, the download
    glyphs.py  the glyph table of the Utsaah font (data/pdf/), and the command that builds it from the font file
    hindi.py   the repairs of the Hindi text after the glyph table
    layout.py  the lines of a page, the headings, the labels, the sections and the turns
    kinds.py   the kind of a section from its heading, and the debate type string that the site reads
    gate.py    the counts of a day and the quality gate over them
    day.py     the command that reads one day and writes day.json, day.txt and check.txt
    config.py  the three settings in .env: TORKO_DAILY_SOURCE, TORKO_PDF_FROM, TORKO_PDF_REVIEW

The steps of the daily job and the manual review (they read and write the database):
    fetch_sittings.py  reads each new or changed day of the current session into provisional debates
    promote.py         moves a sitting whose paid stages are done to the review, or to the site
    retire.py          deletes the provisional debates of sittings with every row that depends on them
    review.py          the manual review: the report, the name corrections, the approval or the rejection
    report.py          the lines of the PDF path at the end of the run log
"""
