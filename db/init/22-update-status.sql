-- The record of the daily update job: one row for each run, and the stage of each debate that the job fetched.
-- Two tables in the schema pipeline. The site does not read them. This file runs after 15-schemas.sql.
--
-- update_runs: one row for each start of the job. src/torko/jobs/status.py writes it.
--   status    running while the job works, then done or failed. A new start marks an old running row as failed.
--   report    the count of debates at each stage when the run ended, and the tokens of each step, model and price tier.
--
-- debate_update_status: one row for each debate that arrived after the first run of the job started.
-- A debate from before the job has no row, so no step of the job selects it.
--   run_id    the run that registered the debate, as a record only. No step selects by it.
--   status    the last stage that the debate completed. The order of the stages:
--             fetched, parsed, named, summarised, tagged, bills, stances, published.
--             Each step works on the debates at the stage before its own. A step of the stage "summarised" works on
--             the debates at "named". `needs review` stops the debate: no step selects it until a person moves it.
--   note      why a person or a check stopped the debate.
CREATE TABLE IF NOT EXISTS pipeline.update_runs (
    id           INTEGER     GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    started_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at  TIMESTAMPTZ,
    status       TEXT        NOT NULL DEFAULT 'running' CHECK (status IN ('running', 'done', 'failed')),
    report       JSONB       NOT NULL DEFAULT '{}'::jsonb
);

CREATE TABLE IF NOT EXISTS pipeline.debate_update_status (
    debate_id   BIGINT      PRIMARY KEY REFERENCES app.debates(id) ON DELETE CASCADE,
    run_id      INTEGER     NOT NULL REFERENCES pipeline.update_runs(id),
    status      TEXT        NOT NULL CHECK (status IN ('fetched', 'parsed', 'named', 'summarised', 'tagged', 'bills',
                                                       'stances', 'published', 'needs review')),
    note        TEXT,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS debate_update_status_status_idx ON pipeline.debate_update_status (status);

COMMENT ON TABLE pipeline.update_runs IS 'kind: job state. One row for each run of the daily update job. Step: src/torko/jobs/status.py.';
COMMENT ON TABLE pipeline.debate_update_status IS 'kind: job state. The last stage that each new debate completed in the daily update job. Step: src/torko/jobs/status.py.';
