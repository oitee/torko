"""One-time import, run on 2026-11-19: create the table subject_units and save the units of the subjects in use.

The subjects in use came from the run of 2026-11-06. Its units are in tags/subject_groups/results/carry_new_units_2026-11-06.pkl
(the cache of subject_join.py candidates). The column units of results/subjects_v1.tsv gives the unit indexes of each subject.
The script checks that the saved set gives the same subject keys as the table subjects. A second run adds 0 rows.

    source .venv/bin/activate && set -a && source .env && set +a
    python3 scripts/import_subject_units.py
"""
import csv, pickle, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from sqlalchemy import text
from db import get_engine
from scripts.subject_join import unit_key
from scripts.subject_answers import add_units, check_unit_rows, read_unit_rows
R = Path("tags/subject_groups/results")
units = pickle.load((R / "carry_new_units_2026-11-06.pkl").open("rb"))["units"]
rows = []
for r in csv.DictReader((R / "subjects_v1.tsv").open(), delimiter="\t"):
    key = " ".join(map(str, sorted(int(x) for x in r["name_ids"].split())))
    rows += [{"name_ids": unit_key(units[int(i)]), "subject_key": key} for i in r["units"].split("+")]
print("rows", len(rows), "problems", check_unit_rows(rows)[:3])
eng = get_engine()
with eng.begin() as c:
    c.execute(text(Path("db/init/14-subject-units.sql").read_text()))
    print("added", add_units(c, rows))
with eng.begin() as c:
    print("second add", add_units(c, rows))
with eng.connect() as c:
    got = read_unit_rows(c)
    keys = {k for (k,) in c.execute(text("SELECT subject_key FROM subjects"))}
print("read back", len(got), "subjects in table subjects", len(keys), "equal keys", {r["subject_key"] for r in got} == keys)
