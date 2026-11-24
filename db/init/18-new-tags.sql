-- The new tags from large subjects with no tag. Three tables in the schema pipeline. The site reads none of them.
-- This file runs after 15-schemas.sql, so it creates each table in its schema by name.
--
-- A subject is keyed by its entity name IDs, sorted as numbers and joined by spaces, as in subjects.subject_key.
--
-- new_tag_answers: the answer of a model for one subject. src/torko/enrich/tags/build_new_tags.py ask writes the rows. The rows with
-- prompt_version 'job_folder' came one time from the review file of an earlier flow (the column imported_from).
--
-- decision   new: the subject needs a tag of its own (name, type, domain). existing: a tag that exists means the same
--            thing (tag). general: too general to help a reader. other: not a subject. disputed: no two reviewers of
--            the earlier flow agreed.
-- note       the short reason of the model. NULL when it gave none.
-- carried_from  for a row that src/torko/enrich/subjects/subject_carry.py copied: the old subject key.
--
-- The table only takes new rows. A subject with a row is not asked again.
CREATE TABLE IF NOT EXISTS pipeline.new_tag_answers (
    id              BIGINT   GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    subject_key     TEXT     NOT NULL CHECK (subject_key ~ '^[0-9]+( [0-9]+)*$'),
    decision        TEXT     NOT NULL CHECK (decision IN ('new', 'existing', 'general', 'other', 'disputed')),
    tag             TEXT,
    name            TEXT,
    type            TEXT,
    domain          TEXT,
    note            TEXT,
    model_id        SMALLINT REFERENCES app.models(id),
    prompt_version  TEXT     NOT NULL,
    imported_from   TEXT,
    carried_from    TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (decision <> 'existing' OR tag IS NOT NULL),
    CHECK (decision <> 'new' OR name IS NOT NULL)
);

CREATE INDEX IF NOT EXISTS new_tag_answers_subject_idx ON pipeline.new_tag_answers (subject_key);

-- new_tag_decisions: the decision of a manual review on one answer. src/torko/enrich/tags/build_new_tags.py review-export writes the
-- open answers to a file outside git. A person marks each line. review-import stores the decisions here. The tag list
-- of the source subjects_v1 is built from the rows with decision new (src/torko/enrich/tags/build_new_tags.py, src/torko/enrich/tags/load_tags.py).
--
-- decision   the same values as in new_tag_answers, and no: the person rejected the answer, and the subject gets no tag.
-- aliases    other names of a new tag, joined by |. NULL for none.
-- edited     true when the person changed the answer of the model. When two rows propose one tag, an edited row wins.
-- reason     the reason of the person. NULL when none was given.
-- carried_from  for a row that src/torko/enrich/subjects/subject_carry.py copied: the old subject key.
--
-- The table only takes new rows. For each subject, the newest row wins, and the older rows stay in the record.
CREATE TABLE IF NOT EXISTS pipeline.new_tag_decisions (
    id              BIGINT   GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    subject_key     TEXT     NOT NULL CHECK (subject_key ~ '^[0-9]+( [0-9]+)*$'),
    decision        TEXT     NOT NULL CHECK (decision IN ('new', 'existing', 'general', 'other', 'no')),
    tag             TEXT,
    name            TEXT,
    type            TEXT,
    domain          TEXT,
    aliases         TEXT,
    edited          BOOLEAN  NOT NULL DEFAULT false,
    reason          TEXT,
    imported_from   TEXT,
    carried_from    TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (decision <> 'existing' OR tag IS NOT NULL),
    CHECK (decision <> 'new' OR name IS NOT NULL)
);

CREATE INDEX IF NOT EXISTS new_tag_decisions_subject_idx ON pipeline.new_tag_decisions (subject_key);

-- new_tag_descriptions: the description of one new tag, written by the LLM (src/torko/enrich/tags/build_new_tags.py describe).
-- The table only takes new rows. For each tag name, the newest row wins.
CREATE TABLE IF NOT EXISTS pipeline.new_tag_descriptions (
    id              BIGINT   GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tag             TEXT     NOT NULL,
    description     TEXT     NOT NULL CHECK (description <> ''),
    model_id        SMALLINT REFERENCES app.models(id),
    prompt_version  TEXT     NOT NULL,
    imported_from   TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS new_tag_descriptions_tag_idx ON pipeline.new_tag_descriptions (tag);

COMMENT ON TABLE pipeline.new_tag_answers IS 'kind: answer. Paid. Only takes new rows. The answer of the LLM for each large subject with no tag: a new tag, an existing tag, too general, or not a subject. Step: src/torko/enrich/tags/build_new_tags.py.';
COMMENT ON TABLE pipeline.new_tag_decisions IS 'kind: answer. A manual review. Only takes new rows. The decision of a person on each answer of new_tag_answers. Step: src/torko/enrich/tags/build_new_tags.py review-import.';
COMMENT ON TABLE pipeline.new_tag_descriptions IS 'kind: answer. Paid. Only takes new rows. The description of each new tag. Step: src/torko/enrich/tags/build_new_tags.py.';
