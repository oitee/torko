-- The files in this folder build the whole schema on an empty database.
--
-- docker-compose.yml mounts this folder as /docker-entrypoint-initdb.d. Postgres
-- runs the files in name order, one time only, when the container starts with an
-- empty data volume. An existing volume never runs them again.
--
-- Each file shows the CURRENT shape of its tables. Only 15-schemas.sql holds ALTER statements: it moves the tables.
-- To change the schema:
--   1. Edit the CREATE statement in the file of that area.
--   2. Run the matching ALTER statement by hand on each existing database.
-- A production server gets a copy of a whole database (schema and data
-- together), so it never needs the ALTER statements.
--
-- The files:
--   01-extensions.sql          the two extensions
--   02-members.sql             terms, members, parties, chair roles, label fixes
--   03-debates.sql             the debates as fetched from sansad.in
--   04-speeches-and-turns.sql  the parser output: speeches and turns
--   05-tags.sql                the tag list and the tag vectors
--   06-tag-pipeline.sql        the tag pipeline: extractions, candidates, links
--   07 to 14                   bills, stances, arguments, stored views, subject answers
--   15-schemas.sql             the layout: moves each table into pipeline, app, or live; the views of the site;
--                              the site user; a comment on each table.
--   16-site-user.sh            the password of the site user, from TORKO_WEB_PASSWORD
--   17-tag-merges.sql          the marks of tag pairs and the review decisions on merges, created in pipeline

-- vector: the pgvector type for embeddings.
-- pg_trgm: trigram matching for names.
CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public;
CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public;
