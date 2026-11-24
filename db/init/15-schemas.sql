-- The layout of the database: three schemas, the views of the site, the site user, and a comment on each table.
--
-- The files 02 to 14 create each table in the schema public. This file runs last. It moves each table into one of
-- three schemas. The line between them is "who reads the table":
--
--   pipeline  the work area of the build steps. Only the scripts read these tables. The site user has no right here.
--   app       each table and view that the public site reads. The site user can read them, and write nothing.
--   live      the one table that the site writes: query_vectors.
--
-- The extensions vector and pg_trgm stay in public, so each search path ends with public.
-- The scripts log in as the owner and get the path pipeline, app, live, public (the default of the database).
-- The site logs in as torko_web and gets the path app, live, public.
--
-- A view in app reads a table in pipeline. A view runs with the rights of its owner, so the site user can read the
-- view with no right on the table behind it. The view holds no rows of its own, so no second copy of a fact exists.
--
-- Each table has a comment that starts with its kind. tests/test_table_comments.py checks them.
--   source      data as it came from an outside source, for example sansad.in. A fetch can get it again.
--   answer      model answers or manual decisions. A run again costs money or a review, so each backup must hold them.
--   built       a script builds it from other tables and files at no model cost. The comment names the script.
--   site state  rows that the site writes while it runs.
--   job state   the record of the daily update job: its runs and the stage of each new debate. Each backup
--               must hold it, so that a restored job does not do the same work again.
--   view        a view: it holds no rows.
--
-- On an existing database, run this file one time, after a full dump. ALTER ... SET SCHEMA changes no data.

CREATE SCHEMA IF NOT EXISTS pipeline;
CREATE SCHEMA IF NOT EXISTS app;
CREATE SCHEMA IF NOT EXISTS live;

-- Two tables of a question reader that no program uses.
DROP TABLE IF EXISTS ask_answers;
DROP TABLE IF EXISTS ask_llm_days;

-- ---------- app: what the site reads ----------

ALTER TABLE lok_sabhas SET SCHEMA app;
ALTER TABLE states SET SCHEMA app;
ALTER TABLE parties SET SCHEMA app;
ALTER TABLE persons SET SCHEMA app;
ALTER TABLE speakers SET SCHEMA app;
ALTER TABLE speaker_roles SET SCHEMA app;
ALTER TABLE mpcode_aliases SET SCHEMA app;
ALTER TABLE debates SET SCHEMA app;
ALTER TABLE speeches SET SCHEMA app;
ALTER TABLE turns SET SCHEMA app;
ALTER TABLE speech_search SET SCHEMA app;
ALTER TABLE models SET SCHEMA app;
ALTER TABLE tags SET SCHEMA app;
ALTER TABLE tag_embeddings SET SCHEMA app;
ALTER TABLE tag_related SET SCHEMA app;
ALTER TABLE speech_summary_embeddings SET SCHEMA app;
ALTER TABLE subjects SET SCHEMA app;
ALTER TABLE subject_names SET SCHEMA app;
ALTER TABLE bills SET SCHEMA app;
ALTER TABLE debate_bills SET SCHEMA app;
ALTER TABLE speech_stances SET SCHEMA app;
ALTER TABLE speech_arguments SET SCHEMA app;
ALTER TABLE bill_arguments SET SCHEMA app;
ALTER MATERIALIZED VIEW speech_tags_mv SET SCHEMA app;
ALTER MATERIALIZED VIEW speech_party_mv SET SCHEMA app;

-- ---------- live: what the site writes ----------

ALTER TABLE query_vectors SET SCHEMA live;

-- ---------- pipeline: what only the build steps read ----------

ALTER TABLE speech_extractions SET SCHEMA pipeline;
ALTER TABLE speech_items SET SCHEMA pipeline;
ALTER TABLE entity_names SET SCHEMA pipeline;
ALTER TABLE label_aliases SET SCHEMA pipeline;
ALTER TABLE label_resolutions SET SCHEMA pipeline;
ALTER TABLE bill_extractions SET SCHEMA pipeline;
ALTER TABLE argument_extractions SET SCHEMA pipeline;
ALTER TABLE argument_vectors SET SCHEMA pipeline;
ALTER TABLE subject_pair_answers SET SCHEMA pipeline;
ALTER TABLE subject_labels SET SCHEMA pipeline;
ALTER TABLE subject_parents SET SCHEMA pipeline;
ALTER TABLE subject_units SET SCHEMA pipeline;
ALTER VIEW speaker_periods SET SCHEMA pipeline;

-- ---------- the views of the site ----------

-- The kept items of each speech, with only the columns that the site reads. The items that the check dropped, the
-- judge answers, and the raw model output stay in pipeline.speech_items. The Method page shows the dropped items of
-- one sample speech: src/torko/web/build_snapshots.py reads them from pipeline.speech_items when it builds that page.
CREATE VIEW app.speech_item_list AS
SELECT id, speech_id, list, position, name, mention, mention_found, source, tag_id, entity_name_id
FROM pipeline.speech_items
WHERE kept;

-- The entity names, with their link to a tag. The name vectors and the raw link answers stay in pipeline.
CREATE VIEW app.entity_name_list AS
SELECT id, name, type, n_speeches, link_status, tag_id
FROM pipeline.entity_names;

-- The summary and the language of each speech. The raw model output stays in pipeline.speech_extractions.
CREATE VIEW app.speech_summaries AS
SELECT speech_id, summary, language, model_id
FROM pipeline.speech_extractions;

-- ---------- the comments ----------

COMMENT ON TABLE app.lok_sabhas IS 'kind: source. The terms of the Lok Sabha that the data covers, and their dates. Rows: db/init/02-members.sql.';
COMMENT ON TABLE app.states IS 'kind: source. The states and their codes. Step: src/torko/identity/load_party_history.py.';
COMMENT ON TABLE app.parties IS 'kind: source. The parties of the member lists. Step: src/torko/identity/load_roster.py and src/torko/identity/load_party_history.py.';
COMMENT ON TABLE app.persons IS 'kind: source. One row for each member, from sansad.in. Step: src/torko/identity/load_roster.py. Some rows come from a manual review (src/torko/identity/load_added_people.py).';
COMMENT ON TABLE app.speakers IS 'kind: source. The seat and the party of each member in each term. Step: src/torko/identity/load_roster.py and src/torko/identity/load_party_history.py.';
COMMENT ON TABLE app.speaker_roles IS 'kind: source. The chair roles and their dates. Rows: db/init/02-members.sql.';
COMMENT ON TABLE app.mpcode_aliases IS 'kind: built. The old member codes of sansad.in and their person. Step: src/torko/identity/populate_mpcode_aliases.py.';
COMMENT ON TABLE app.debates IS 'kind: source. The debates as fetched from sansad.in, with the source HTML. Step: src/torko/ingest/import_debates.py.';
COMMENT ON TABLE app.speeches IS 'kind: built. The turns of one member in one run, grouped. Step: src/torko/ingest/populate_speeches.py.';
COMMENT ON TABLE app.turns IS 'kind: built. The speaking turns that the parser reads from debates. Step: src/torko/ingest/populate_turns.py. The names also use the answers in pipeline.label_aliases, and data/turn_text_repairs.tsv.';
COMMENT ON TABLE app.speech_search IS 'kind: built. The word index of each speech for the search. Step: src/torko/web/build_speech_search.py.';
COMMENT ON TABLE app.models IS 'kind: answer. The name of each model that wrote an answer. Step: src/torko/llm/client.py adds a row at the first answer of a model.';
COMMENT ON TABLE app.tags IS 'kind: answer. The tag list, from an LLM run and a manual review. Step: src/torko/enrich/tags/load_tags.py.';
COMMENT ON TABLE app.tag_embeddings IS 'kind: answer. The vector of each tag. Each vector is a paid model call. Step: src/torko/enrich/tags/embed_tags.py.';
COMMENT ON TABLE app.tag_related IS 'kind: built. The related tags of each tag. Step: src/torko/web/build_tag_related.py.';
COMMENT ON TABLE app.speech_summary_embeddings IS 'kind: answer. The vector of each speech summary. Each vector is a paid model call. Step: src/torko/enrich/summaries/embed_summaries.py.';
COMMENT ON TABLE app.subjects IS 'kind: built. The specific subjects under the tags. Step: src/torko/enrich/subjects/load_subjects.py.';
COMMENT ON TABLE app.subject_names IS 'kind: built. The entity names of each subject. Step: src/torko/enrich/subjects/load_subjects.py.';
COMMENT ON TABLE app.bills IS 'kind: answer. The bills that an LLM found in the debates. Step: src/torko/enrich/bills/extract_bills.py.';
COMMENT ON TABLE app.debate_bills IS 'kind: answer. The bills of each debate. Step: src/torko/enrich/bills/extract_bills.py.';
COMMENT ON TABLE app.speech_stances IS 'kind: answer. The stance of each speech on its bill. Step: src/torko/enrich/stance/judge_stances.py.';
COMMENT ON TABLE app.speech_arguments IS 'kind: answer. The points of each speech for or against its bill. Step: src/torko/enrich/arguments/extract_arguments.py.';
COMMENT ON TABLE app.bill_arguments IS 'kind: answer. The reasons of each bill and side. Step: src/torko/enrich/arguments/group_arguments.py.';
COMMENT ON MATERIALIZED VIEW app.speech_tags_mv IS 'kind: built. The tags of each speech. Step: src/torko/web/refresh_speech_tags.py.';
COMMENT ON MATERIALIZED VIEW app.speech_party_mv IS 'kind: built. The party of the member of each speech at the debate date. Step: src/torko/web/refresh_speech_tags.py.';

COMMENT ON TABLE live.query_vectors IS 'kind: site state. The vector of each search text, so that a repeat search needs no model call. The site adds the rows.';

COMMENT ON TABLE pipeline.speech_extractions IS 'kind: answer. The LLM summary, language, and raw output of each speech. Step: src/torko/enrich/summaries/extract_entities.py.';
COMMENT ON TABLE pipeline.speech_items IS 'kind: answer. The candidate items of each speech, with the judge answer and the link. Step: src/torko/enrich/summaries/extract_entities.py, src/torko/enrich/tags/judge_items.py, src/torko/enrich/tags/link_entities.py.';
COMMENT ON TABLE pipeline.entity_names IS 'kind: answer. Each distinct entity name, its vector, and its link to a tag. Step: src/torko/enrich/tags/link_entities.py.';
COMMENT ON TABLE pipeline.label_aliases IS 'kind: answer. The person behind each printed speaker label. Only takes new rows. Step: src/torko/identity/label_aliases.py.';
COMMENT ON TABLE pipeline.label_resolutions IS 'kind: answer. The raw answer of each label decision. Step: src/torko/identity/resolve_labels.py.';
COMMENT ON TABLE pipeline.bill_extractions IS 'kind: answer. The raw LLM output of the bill step. Step: src/torko/enrich/bills/extract_bills.py.';
COMMENT ON TABLE pipeline.argument_extractions IS 'kind: answer. The raw LLM output of the argument step. Step: src/torko/enrich/arguments/extract_arguments.py.';
COMMENT ON TABLE pipeline.argument_vectors IS 'kind: answer. The vector of each point of a speech. Each vector is a paid model call. Step: src/torko/enrich/arguments/embed_arguments.py.';
COMMENT ON TABLE pipeline.subject_pair_answers IS 'kind: answer. Paid. Only takes new rows. The join and chain answers of the subject step. Step: src/torko/enrich/subjects/subject_join.py.';
COMMENT ON TABLE pipeline.subject_labels IS 'kind: answer. Paid. Only takes new rows. The label of each subject. Step: src/torko/enrich/subjects/subject_join.py.';
COMMENT ON TABLE pipeline.subject_parents IS 'kind: answer. The parent tag of each subject. Step: src/torko/enrich/subjects/subject_parents.py.';
COMMENT ON TABLE pipeline.subject_units IS 'kind: built. Only takes new rows. The name groups behind the subjects in use. Step: src/torko/enrich/subjects/load_subjects.py. A later run cannot build an old set again.';
COMMENT ON VIEW pipeline.speaker_periods IS 'kind: view. The periods of each chair role.';

COMMENT ON VIEW app.speech_item_list IS 'kind: view. The kept rows of pipeline.speech_items.';
COMMENT ON VIEW app.entity_name_list IS 'kind: view. Reads pipeline.entity_names.';
COMMENT ON VIEW app.speech_summaries IS 'kind: view. Reads pipeline.speech_extractions.';

-- ---------- the search paths ----------

DO $$
BEGIN
    EXECUTE format('ALTER DATABASE %I SET search_path = pipeline, app, live, public', current_database());
END $$;

-- ---------- the site user ----------

-- The role has no password here. db/init/16-site-user.sh sets it from TORKO_WEB_PASSWORD, or you set it by hand.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'torko_web') THEN
        CREATE ROLE torko_web LOGIN;
    END IF;
END $$;

ALTER ROLE torko_web SET search_path = app, live, public;
GRANT USAGE ON SCHEMA app, live TO torko_web;
GRANT SELECT ON ALL TABLES IN SCHEMA app TO torko_web;
GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA live TO torko_web;
ALTER DEFAULT PRIVILEGES IN SCHEMA app GRANT SELECT ON TABLES TO torko_web;
ALTER DEFAULT PRIVILEGES IN SCHEMA live GRANT SELECT, INSERT, UPDATE ON TABLES TO torko_web;
