-- The answers of the decision model on pairs of bill names that can be one bill. One table in the schema pipeline.
-- The site does not read it. This file runs after 15-schemas.sql, so it creates the table in its schema by name.
--
-- bill_merge_answers: one answer on one pair. src/torko/enrich/bills/merge_bills.py --judge writes the rows. --apply reads them
-- and sets bills.merged_into and bills.next_id. The rows with imported_from set came one time from an earlier file.
--
-- key_a, key_b    the bill_key of the two bills, as in app.bills.
-- name_a, name_b  the two names, as the model read them.
-- similarity      the pg_trgm similarity of the two names.
-- p_same, p_different, p_unsure  the probabilities of the three choices.
-- decision        merge: p_same is SAME_P or more, so the two bills are one bill. apart: the bills stay two rows.
-- judged_by       the decision model and the version of the question.
--
-- The table only takes new rows. For each pair, the newest row wins, and the older rows stay in the record.
CREATE TABLE IF NOT EXISTS pipeline.bill_merge_answers (
    id              BIGINT   GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    key_a           TEXT     NOT NULL,
    key_b           TEXT     NOT NULL,
    name_a          TEXT     NOT NULL,
    name_b          TEXT     NOT NULL,
    similarity      REAL     NOT NULL,
    p_same          REAL     NOT NULL,
    p_different     REAL     NOT NULL,
    p_unsure        REAL     NOT NULL,
    decision        TEXT     NOT NULL CHECK (decision IN ('merge', 'apart')),
    judged_by       TEXT     NOT NULL,
    imported_from   TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (key_a <> key_b)
);

CREATE INDEX IF NOT EXISTS bill_merge_answers_pair_idx ON pipeline.bill_merge_answers (key_a, key_b);

COMMENT ON TABLE pipeline.bill_merge_answers IS 'kind: answer. Paid. Only takes new rows. The answer of the decision model on each pair of bill names that can be one bill. Step: src/torko/enrich/bills/merge_bills.py.';
