-- The provisional debates of the uncorrected PDF, and the rule that hides them from the site until they are published.
-- This file runs after 15-schemas.sql and 23-debate-id.sql. It is safe to run again: each part checks the current
-- shape first.
--
-- A sitting day of the Lok Sabha is on sansad.in as uncorrected PDF files the day after the sitting. The HTML debate
-- pages come one to three months later. The daily job reads the PDF files of a day into provisional debates.
--
-- app.sittings: one row for each read of a day. A day that sansad.in changes (a new file, or a file with a new size)
-- is read again, and the new read gets the next version. The old version stays on the site until the new version is
-- published. Then the old version is retired: its debates are deleted, and its state becomes `replaced`.
--   files        the PDF files that the read used: [{"name", "url", "size"}]
--   fingerprint  the sha256 of the file list of sansad.in at the read: names, addresses and sizes of all files.
--                A different fingerprint on a later night means that the day changed.
--   full_day     true when the read used the Full Day PDF. False when it used the hourly PDFs.
--   gate         the counts of the read and the reasons of the quality gate
--   tokens       the token counts of the deleted answers of the version (see retire.py)
--   content_sha256  the hash of the text of the read. A changed file list with the same text keeps the version.
--   state        processing       the paid stages work on the debates
--                failed_gate      the quality gate failed. No debate was written.
--                awaiting_review  the stages are done. A person must approve the sitting.
--                published        the site shows the debates
--                rejected         a person rejected the sitting. Its debates are deleted.
--                replaced         a newer version is published. Its debates are deleted.
--
-- app.debates: a provisional debate has source = 'uncorrected', a sitting_id, a section_no, and no dbslno.
--   type_source  'html' when debate_type comes from sansad.in, 'heading' when the PDF heading rules made it.
--
-- pipeline.provisional_name_decisions: the name corrections of the manual review. One row for each label of a day.
-- The key is the day, not the sitting row, so a new version of the day keeps the corrections.
-- person_id NULL means "this label names no person".

CREATE TABLE IF NOT EXISTS app.sittings (
    id            INTEGER     GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    term          SMALLINT    NOT NULL,
    session       SMALLINT    NOT NULL,
    sitting_date  DATE        NOT NULL,
    version       SMALLINT    NOT NULL,
    files         JSONB       NOT NULL,
    fingerprint   CHAR(64)    NOT NULL,
    full_day      BOOLEAN     NOT NULL,
    gate          JSONB       NOT NULL DEFAULT '{}'::jsonb,
    state         TEXT        NOT NULL CHECK (state IN ('processing', 'failed_gate', 'awaiting_review', 'published',
                                                        'rejected', 'replaced')),
    note          TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    state_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT sittings_day_version UNIQUE (term, session, sitting_date, version)
);
CREATE INDEX IF NOT EXISTS sittings_state_idx ON app.sittings (state);
-- tokens: the token counts of the answers of a version whose debates are deleted (retire.py), so that the cost of the
-- PDF path stays known after a version is replaced or rejected.
ALTER TABLE app.sittings ADD COLUMN IF NOT EXISTS tokens JSONB NOT NULL DEFAULT '{}'::jsonb;
-- content_sha256: the sha256 of the debates that the read wrote (or would write): the section numbers, the titles, the
-- types, and the bodies, with no file address. A new file list with the same content gives no new version.
ALTER TABLE app.sittings ADD COLUMN IF NOT EXISTS content_sha256 CHAR(64);

ALTER TABLE app.debates ADD COLUMN IF NOT EXISTS sitting_id INTEGER REFERENCES app.sittings(id);
ALTER TABLE app.debates ADD COLUMN IF NOT EXISTS section_no SMALLINT;
ALTER TABLE app.debates ADD COLUMN IF NOT EXISTS source TEXT NOT NULL DEFAULT 'html';
ALTER TABLE app.debates ADD COLUMN IF NOT EXISTS type_source TEXT NOT NULL DEFAULT 'html';
ALTER TABLE app.debates ALTER COLUMN dbslno DROP NOT NULL;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'debates_source_check') THEN
        ALTER TABLE app.debates ADD CONSTRAINT debates_source_check CHECK (source IN ('html', 'uncorrected'));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'debates_type_source_check') THEN
        ALTER TABLE app.debates ADD CONSTRAINT debates_type_source_check CHECK (type_source IN ('html', 'heading'));
    END IF;
    -- A provisional debate has a sitting and a section and no dbslno. An HTML debate has a dbslno and no sitting.
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'debates_source_shape') THEN
        ALTER TABLE app.debates ADD CONSTRAINT debates_source_shape CHECK (
            (source = 'html' AND dbslno IS NOT NULL AND sitting_id IS NULL AND section_no IS NULL)
            OR (source = 'uncorrected' AND dbslno IS NULL AND sitting_id IS NOT NULL AND section_no IS NOT NULL));
    END IF;
    -- The natural key of an HTML debate becomes a partial unique index. A provisional debate has no dbslno.
    IF EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'debates_natural_key') THEN
        ALTER TABLE app.debates DROP CONSTRAINT debates_natural_key;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'debates_sitting_section') THEN
        ALTER TABLE app.debates ADD CONSTRAINT debates_sitting_section UNIQUE (sitting_id, section_no);
    END IF;
END $$;
CREATE UNIQUE INDEX IF NOT EXISTS debates_natural_key ON app.debates (loksabha, session, dbslno) WHERE dbslno IS NOT NULL;
CREATE INDEX IF NOT EXISTS debates_sitting_idx ON app.debates (sitting_id) WHERE sitting_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS pipeline.provisional_name_decisions (
    id            INTEGER     GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    term          SMALLINT    NOT NULL,
    sitting_date  DATE        NOT NULL,
    label         TEXT        NOT NULL,
    person_id     INTEGER     REFERENCES app.persons(id),
    note          TEXT,
    decided_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT provisional_name_decisions_label UNIQUE (term, sitting_date, label)
);

COMMENT ON TABLE app.sittings IS 'kind: job state. One row for each read of the uncorrected PDF files of a sitting day, with its version and state. Step: src/torko/ingest/pdf/fetch_sittings.py.';
COMMENT ON TABLE pipeline.provisional_name_decisions IS 'kind: answer. The name corrections of the manual review of a provisional sitting, one row for each label of a day. Step: src/torko/ingest/pdf/review.py.';

-- The site hides the debates of a sitting that is not published. The rule is row-level security for the site user
-- torko_web only. The owner of the tables (the scripts) sees every row, because the rule is not forced on the owner.
--
-- hidden_debate_ids gives the ids of the provisional debates whose sitting is not published. It runs with the rights
-- of its owner, so it sees every row. Each policy calls it once for each query, in a sub-select, so the cost is one
-- small query and an array test for each row. With no provisional sitting, the array is empty.
CREATE OR REPLACE FUNCTION app.hidden_debate_ids() RETURNS BIGINT[]
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = app, pg_temp AS $$
    SELECT coalesce(array_agg(d.id), '{}')
    FROM app.debates d JOIN app.sittings s ON s.id = d.sitting_id
    WHERE s.state <> 'published'
$$;
-- hidden_speech_ids: the speeches of those debates. A policy must not read app.speeches as the site user, because
-- the policy of app.speeches would hide exactly the rows that it looks for.
CREATE OR REPLACE FUNCTION app.hidden_speech_ids() RETURNS BIGINT[]
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = app, pg_temp AS $$
    SELECT coalesce(array_agg(sp.id), '{}')
    FROM app.speeches sp JOIN app.debates d ON d.id = sp.debate_id JOIN app.sittings s ON s.id = d.sitting_id
    WHERE s.state <> 'published'
$$;
REVOKE ALL ON FUNCTION app.hidden_debate_ids() FROM PUBLIC;
REVOKE ALL ON FUNCTION app.hidden_speech_ids() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.hidden_debate_ids() TO torko_web;
GRANT EXECUTE ON FUNCTION app.hidden_speech_ids() TO torko_web;

ALTER TABLE app.debates ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.speeches ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.turns ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.speech_search ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS site_sees_published ON app.debates;
DROP POLICY IF EXISTS site_sees_published ON app.speeches;
DROP POLICY IF EXISTS site_sees_published ON app.turns;
DROP POLICY IF EXISTS site_sees_published ON app.speech_search;
CREATE POLICY site_sees_published ON app.debates FOR SELECT TO torko_web
    USING (id <> ALL (CAST((SELECT app.hidden_debate_ids()) AS BIGINT[])));
CREATE POLICY site_sees_published ON app.speeches FOR SELECT TO torko_web
    USING (debate_id <> ALL (CAST((SELECT app.hidden_debate_ids()) AS BIGINT[])));
CREATE POLICY site_sees_published ON app.turns FOR SELECT TO torko_web
    USING (debate_id <> ALL (CAST((SELECT app.hidden_debate_ids()) AS BIGINT[])));
CREATE POLICY site_sees_published ON app.speech_search FOR SELECT TO torko_web
    USING (speech_id <> ALL (CAST((SELECT app.hidden_speech_ids()) AS BIGINT[])));

GRANT SELECT ON app.sittings TO torko_web;
