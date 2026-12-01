"""Read the uncorrected PDF of one Lok Sabha sitting day and split it into sections and speaker turns.

sansad.in publishes the uncorrected text of a sitting the day after it, as PDF files. The HTML debate pages come one
to three months later. This package reads only the "Full Day" PDF of a sitting. It never reads the hourly PDFs.

The modules:
    files.py   the sansad.in file list of a sitting, the rule that a sitting is complete, the download
    glyphs.py  the glyph table of the Utsaah font (data/pdf/), and the command that builds it from the font file
    hindi.py   the repairs of the Hindi text after the glyph table
    layout.py  the lines of a page, the headings, the labels, the sections and the turns
    kinds.py   the kind of a section from its heading, and the debate type string that the site reads
    gate.py    the counts of a day and the quality gate over them
    day.py     the command that reads one day and writes day.json, day.txt and check.txt

The package has no database access.
"""
