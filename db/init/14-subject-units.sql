-- subject_units: the units (groups of entity names) that made the subjects in use, one row for each unit.
-- src/torko/enrich/subjects/load_subjects.py writes one full set of rows in the same transaction that loads the table subjects.
-- The next monthly run reads the newest set (src/torko/enrich/subjects/subject_carry.py sort). It keeps the stored answers of a unit
-- that only gained close names. The database cannot give the units again: the table subjects holds the names of each
-- subject, but not the units inside it.
--
-- name_ids      the entity name IDs of the unit, sorted and joined by spaces.
-- subject_key   the subject of the unit: all name IDs of the subject, sorted and joined by spaces, as in subjects.
-- saved_at      the time of the load. All rows of one set have the same value, because now() gives the start time
--               of the transaction. The newest saved_at is the set in use.
--
-- The table only takes new rows. A load that gives the same set as the newest set adds no rows.
CREATE TABLE IF NOT EXISTS subject_units (
    id           BIGINT      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name_ids     TEXT        NOT NULL CHECK (name_ids ~ '^[0-9]+( [0-9]+)*$'),
    subject_key  TEXT        NOT NULL CHECK (subject_key ~ '^[0-9]+( [0-9]+)*$'),
    saved_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (saved_at, name_ids)
);

CREATE INDEX IF NOT EXISTS subject_units_saved_idx ON subject_units (saved_at);
