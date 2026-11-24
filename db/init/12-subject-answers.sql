-- subject_pair_answers: the answers of the subject join step and the chain step. Each row says whether two groups of
-- entity names are one specific subject. src/torko/enrich/subjects/subject_join.py asks the model and writes the rows.
-- src/torko/enrich/subjects/subject_carry.py copies the answers of a group that only gained close names. The rows with
-- prompt_version 'job_folder' came one time from the answer files of an earlier flow (the column imported_from).
--
-- A group is keyed by its entity name IDs, sorted and joined by spaces, for example '122392' or '2316 2335 17643'.
-- The two keys of a pair are in byte order (name_ids_a < name_ids_b), so each pair has one form only.
--
-- The table only takes new rows. No program changes or deletes a row. A pair with a row is not asked again.
-- When the rows of one pair disagree, the answer `different` wins (src/torko/enrich/subjects/subject_answers.py).
--
-- question         join: a candidate pair of near groups. chain: a pair inside a chain of joined groups.
-- confidence       high or low, from the LLM. NULL when the answer did not record it.
-- centre_distance  the cosine distance of the centres of the two groups, from the join step. NULL for a chain pair.
-- model_id         the model that answered. NULL for an imported row, because the old files did not record it.
-- prompt_version   the prompt file of the answer (for example join_v1), job_folder for an imported row, or carry.
-- imported_from    the file that held an imported row.
-- carried_from     for a copied row: the old pair, as 'name_ids_a|name_ids_b'.
CREATE TABLE IF NOT EXISTS subject_pair_answers (
    id               BIGINT   GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name_ids_a       TEXT     NOT NULL,
    name_ids_b       TEXT     NOT NULL,
    question         TEXT     NOT NULL CHECK (question IN ('join', 'chain')),
    decision         TEXT     NOT NULL CHECK (decision IN ('same', 'different')),
    confidence       TEXT     CHECK (confidence IN ('high', 'low')),
    centre_distance  REAL,
    model_id         SMALLINT REFERENCES models(id),
    prompt_version   TEXT     NOT NULL,
    imported_from    TEXT,
    carried_from     TEXT,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (name_ids_a COLLATE "C" < name_ids_b COLLATE "C"),
    CHECK (name_ids_a ~ '^[0-9]+( [0-9]+)*$' AND name_ids_b ~ '^[0-9]+( [0-9]+)*$')
);

CREATE INDEX IF NOT EXISTS subject_pair_answers_pair_idx ON subject_pair_answers (name_ids_a, name_ids_b);
