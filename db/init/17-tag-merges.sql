-- The merges of tags that mean the same thing. Two tables in the schema pipeline. The site reads neither of them.
-- This file runs after 15-schemas.sql, so it creates each table in its schema by name.
--
-- tag_pair_answers: the mark of a model on one pair of tags that split the vote of the link step (stage 5).
-- src/torko/enrich/tags/split_vote_pairs.py finds the pairs, asks the LLM, and writes the rows. The rows with prompt_version
-- 'job_folder' came one time from the mark files of an earlier flow (the column imported_from).
--
-- tag_a, tag_b    the two tag names, in byte order (tag_a < tag_b), so each pair has one form only.
-- mark            merge: one thing. broad_narrow: one tag is a part or a kind of the other. related: connected
--                 subjects that need two pages. different: no close connection.
-- keep            for a merge: the tag that stays, tag_a or tag_b. NULL for the other marks.
-- confidence      high or low.
-- note            the short reason of the model. NULL when it gave none.
--
-- The table only takes new rows. No program changes or deletes a row. A pair with a row is not asked again.
CREATE TABLE IF NOT EXISTS pipeline.tag_pair_answers (
    id              BIGINT   GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tag_a           TEXT     NOT NULL,
    tag_b           TEXT     NOT NULL,
    mark            TEXT     NOT NULL CHECK (mark IN ('merge', 'broad_narrow', 'related', 'different')),
    keep            TEXT,
    confidence      TEXT     CHECK (confidence IN ('high', 'low')),
    note            TEXT,
    model_id        SMALLINT REFERENCES app.models(id),
    prompt_version  TEXT     NOT NULL,
    imported_from   TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (tag_a COLLATE "C" < tag_b COLLATE "C"),
    CHECK ((mark = 'merge') = (keep IS NOT NULL)),
    CHECK (keep IS NULL OR keep IN (tag_a, tag_b))
);

CREATE INDEX IF NOT EXISTS tag_pair_answers_pair_idx ON pipeline.tag_pair_answers (tag_a, tag_b);

-- tag_merge_decisions: the decisions of a manual review on the merge marks. One row is one decision.
-- src/torko/enrich/tags/split_vote_pairs.py review-export writes the open merge marks to a file outside git. A person fills the file.
-- src/torko/enrich/tags/split_vote_pairs.py review-import stores each decision here. tag_merges.py reads the decisions, and
-- src/torko/enrich/tags/apply_tag_merges.py and src/torko/enrich/tags/load_tags.py apply them to the table tags.
--
-- decision   merge: tag_from goes into tag_into. no: the pair tag_from, tag_into stays two tags, in byte order.
--            target: tag_into is the kept tag of its whole group of merges (a chain or a loop). tag_from is NULL.
-- new_name   merge or target: the new name of the kept tag. NULL for no change.
-- new_type   merge: the new type of the kept tag. NULL for no change.
-- reason     the reason of the person. NULL when none was given.
--
-- The table only takes new rows. For each pair, the newest row of merge or no wins. For each kept tag, the newest
-- target row wins. So a later decision replaces an earlier one, and the earlier one stays in the record.
CREATE TABLE IF NOT EXISTS pipeline.tag_merge_decisions (
    id              BIGINT   GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    decision        TEXT     NOT NULL CHECK (decision IN ('merge', 'no', 'target')),
    tag_from        TEXT,
    tag_into        TEXT     NOT NULL,
    new_name        TEXT,
    new_type        TEXT,
    reason          TEXT,
    imported_from   TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK ((decision = 'target') = (tag_from IS NULL)),
    CHECK (tag_from IS DISTINCT FROM tag_into),
    CHECK (decision <> 'no' OR (tag_from COLLATE "C" < tag_into COLLATE "C" AND new_name IS NULL AND new_type IS NULL)),
    CHECK (decision <> 'target' OR new_type IS NULL)
);

COMMENT ON TABLE pipeline.tag_pair_answers IS 'kind: answer. Paid. Only takes new rows. The mark of the LLM on each pair of tags that split the vote of the link step. Step: src/torko/enrich/tags/split_vote_pairs.py.';
COMMENT ON TABLE pipeline.tag_merge_decisions IS 'kind: answer. A manual review. Only takes new rows. The decision of a person on each merge mark, and the kept tag of each group of merges. Step: src/torko/enrich/tags/split_vote_pairs.py review-import.';
