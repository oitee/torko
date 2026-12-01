-- The bill and stance tables find their debate by debate_id, not by (loksabha, session, dbslno).
-- This file runs after 15-schemas.sql. It is safe to run again: each part checks the current shape first.
--
-- Why: a debate from the uncorrected PDF has no dbslno. The bill steps must work for such a debate too.
--
-- pipeline.bill_extractions: debate_id replaces (loksabha, session, dbslno). Unique key (debate_id).
-- app.debate_bills:          debate_id replaces (loksabha, session, dbslno). Unique key (debate_id, position).
-- app.speech_stances:        the three columns go. No column replaces them: the speech gives the debate.
--
-- On delete:
--   bill_extractions and debate_bills go with their debate (ON DELETE CASCADE).
--   speech_stances go with their speech (ON DELETE CASCADE, from 08-stances.sql).
--   A bills row never goes with a debate. A bill can have debates in many sessions.
--
-- The links that do NOT cascade, on purpose:
--   speeches -> debates, turns -> debates, turns -> speeches,
--   speech_extractions -> speeches, speech_items -> speeches, speech_summary_embeddings -> speeches.
-- They stop a delete of a speech that has paid answers. A new parse of a debate deletes its speeches,
-- so without this stop a new parse would delete the summaries and tags of the debate with no error.
-- A step that must delete a debate deletes these rows itself, in one transaction.

-- 1. Add debate_id and fill it from the old key.
ALTER TABLE pipeline.bill_extractions ADD COLUMN IF NOT EXISTS debate_id BIGINT REFERENCES app.debates(id) ON DELETE CASCADE;
ALTER TABLE app.debate_bills ADD COLUMN IF NOT EXISTS debate_id BIGINT REFERENCES app.debates(id) ON DELETE CASCADE;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.columns
               WHERE table_schema = 'pipeline' AND table_name = 'bill_extractions' AND column_name = 'dbslno') THEN
        UPDATE pipeline.bill_extractions x SET debate_id = d.id
        FROM app.debates d
        WHERE (d.loksabha, d.session, d.dbslno) = (x.loksabha, x.session, x.dbslno) AND x.debate_id IS NULL;
    END IF;
    IF EXISTS (SELECT 1 FROM information_schema.columns
               WHERE table_schema = 'app' AND table_name = 'debate_bills' AND column_name = 'dbslno') THEN
        UPDATE app.debate_bills x SET debate_id = d.id
        FROM app.debates d
        WHERE (d.loksabha, d.session, d.dbslno) = (x.loksabha, x.session, x.dbslno) AND x.debate_id IS NULL;
    END IF;
END $$;

-- 2. Every row must have its debate. A row with no debate stops the migration here, before any drop.
ALTER TABLE pipeline.bill_extractions ALTER COLUMN debate_id SET NOT NULL;
ALTER TABLE app.debate_bills ALTER COLUMN debate_id SET NOT NULL;

-- 3. The new unique keys.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'bill_extractions_debate_id') THEN
        ALTER TABLE pipeline.bill_extractions ADD CONSTRAINT bill_extractions_debate_id UNIQUE (debate_id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'debate_bills_debate_position') THEN
        ALTER TABLE app.debate_bills ADD CONSTRAINT debate_bills_debate_position UNIQUE (debate_id, position);
    END IF;
END $$;

-- 4. Drop the old keys and columns. The old unique constraints go with their columns.
ALTER TABLE pipeline.bill_extractions DROP COLUMN IF EXISTS loksabha, DROP COLUMN IF EXISTS session, DROP COLUMN IF EXISTS dbslno;
ALTER TABLE app.debate_bills DROP COLUMN IF EXISTS loksabha, DROP COLUMN IF EXISTS session, DROP COLUMN IF EXISTS dbslno;
ALTER TABLE app.speech_stances DROP COLUMN IF EXISTS loksabha, DROP COLUMN IF EXISTS session, DROP COLUMN IF EXISTS dbslno;
