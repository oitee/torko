-- The official list of government bills of sansad.in, and the columns that the bill step of the uncorrected PDF writes.
-- This file runs after 15-schemas.sql and 24-provisional-sittings.sql. It is safe to run again.
--
-- pipeline.sansad_bills: one row for each government bill of the bill list of sansad.in. load_bill_list.py replaces
-- the whole table each night. Nothing points to its ids, because a new load gives new ids.
--   name           the official English name, as sansad.in prints it, for example 'THE DELIMITATION (SECOND) BILL, 2026'
--   bill_year      the year that sansad.in gives for the bill. It can differ from the year in the name.
--   house          the House of introduction: 'Lok Sabha' or 'Rajya Sabha'
--   introduced_on, passed_ls_on, passed_rs_on, assented_on   dates. Some dates of sansad.in are wrong.
--   status         the status on the day of the load, for example 'Pending' or 'Assented'
-- Records with the same name and year are one row. The row has the earliest introduction and the latest other dates.
CREATE TABLE IF NOT EXISTS pipeline.sansad_bills (
    id             INTEGER  GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name           TEXT     NOT NULL,
    bill_year      SMALLINT NOT NULL,
    house          TEXT,
    ministry       TEXT,
    introduced_on  DATE,
    passed_ls_on   DATE,
    passed_rs_on   DATE,
    assented_on    DATE,
    status         TEXT,
    loaded_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

COMMENT ON TABLE pipeline.sansad_bills IS 'kind: source. The official list of government bills of sansad.in, replaced in full on each load. Step: src/torko/enrich/bills/load_bill_list.py.';

-- app.debate_bills: four columns for a bill that pick_bills.py found in an uncorrected debate. All four are NULL for a
-- bill of an HTML debate.
--   list_name, list_year   the official name and year of the bill that the LLM picked from the list
--   pick_p                 the probability that the decision model gave to the same bill, with no hint
--   row_p                  the probability of the answer of the decision model that found the bills row (or none)
-- The word 'pick' in checks_failed means that the decision model did not pick the same bill.
ALTER TABLE app.debate_bills ADD COLUMN IF NOT EXISTS list_name TEXT;
ALTER TABLE app.debate_bills ADD COLUMN IF NOT EXISTS list_year SMALLINT;
ALTER TABLE app.debate_bills ADD COLUMN IF NOT EXISTS pick_p REAL;
ALTER TABLE app.debate_bills ADD COLUMN IF NOT EXISTS row_p REAL;
