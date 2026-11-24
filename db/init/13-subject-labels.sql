-- subject_labels: the label of each subject with 2 or more names, the title of its page. src/torko/enrich/subjects/subject_join.py
-- ask-labels asks the LLM and writes the rows. src/torko/enrich/subjects/subject_carry.py copies the label of a subject that only gained
-- close names. The rows with prompt_version 'job_folder' came one time from the label file of an earlier flow (the
-- column imported_from).
--
-- subject_key is the sorted list of the entity name IDs of the subject, joined by spaces, as in the table subjects.
-- The table only takes new rows. No program changes or deletes a row. When one subject_key has two or more rows,
-- the newest row wins (src/torko/enrich/subjects/subject_answers.py).
--
-- source          llm: a label of the label step. llm_relabel: a label that a later LLM run wrote again for a
--                 changed subject. A copied row keeps the source of its original.
-- model_id        the model that wrote the label. NULL for an imported row, because the old file did not record it.
-- prompt_version  the prompt file of the label (for example label_v2), job_folder for an imported row, or carry.
-- carried_from    for a copied row: the subject_key of the original.
CREATE TABLE IF NOT EXISTS subject_labels (
    id              BIGINT   GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    subject_key     TEXT     NOT NULL CHECK (subject_key ~ '^[0-9]+( [0-9]+)+$'),
    label           TEXT     NOT NULL CHECK (label <> '' AND label !~ '[\t\r\n]'),
    source          TEXT     NOT NULL CHECK (source IN ('llm', 'llm_relabel')),
    model_id        SMALLINT REFERENCES models(id),
    prompt_version  TEXT     NOT NULL,
    imported_from   TEXT,
    carried_from    TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS subject_labels_key_idx ON subject_labels (subject_key);
