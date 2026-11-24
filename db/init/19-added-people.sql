-- The people who speak in the Lok Sabha but are on no Lok Sabha member list. Three tables in the schema pipeline.
-- The site reads none of them. src/torko/identity/load_added_people.py reads them and writes app.persons and app.speakers.
-- This file runs after 15-schemas.sql, so it creates each table in its schema by name.
--
-- Most of these people are ministers from the Rajya Sabha. The lists of data/person_sources/ come from sansad.in.
-- The rows with imported_from set came one time from the files of a manual review of 5 November 2026.

-- added_people: a person to make, because no row of app.persons is this person.
--
-- rajya_sabha_id     the row of the Rajya Sabha list (data/person_sources/rajya_sabha_members.tsv). NULL when the
--                    person is on no list. Then the exact name is the key.
-- lok_sabha_list_id  the row of the Lok Sabha list of all terms, when the person is also on it. The load does not
--                    use it. It is a record of the review.
-- note               the note of the review. NULL when none was given.
CREATE TABLE IF NOT EXISTS pipeline.added_people (
    id                 BIGINT  GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name               TEXT    NOT NULL UNIQUE CHECK (name <> ''),
    rajya_sabha_id     INTEGER UNIQUE,
    lok_sabha_list_id  INTEGER,
    note               TEXT,
    imported_from      TEXT,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- rajya_sabha_links: a row of the Rajya Sabha list that is a person of app.persons already. This is a person who
-- sat in both Houses. The load writes rajya_sabha_id on that person.
CREATE TABLE IF NOT EXISTS pipeline.rajya_sabha_links (
    id                 BIGINT  GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    rajya_sabha_id     INTEGER NOT NULL UNIQUE,
    person_id          INTEGER NOT NULL UNIQUE REFERENCES app.persons(id),
    note               TEXT,
    imported_from      TEXT,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- added_people_seats: a seat of an added person in one term, from a Wikipedia member list (source_url). Only a
-- person who is on no sansad.in list needs this row. state and party are the names of app.states and the codes of
-- app.parties.
CREATE TABLE IF NOT EXISTS pipeline.added_people_seats (
    id                 BIGINT  GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name               TEXT    NOT NULL REFERENCES pipeline.added_people(name),
    term               SMALLINT NOT NULL,
    seat               TEXT    NOT NULL,
    state              TEXT    NOT NULL,
    party              TEXT    NOT NULL,
    source_url         TEXT    NOT NULL CHECK (source_url LIKE 'https://%'),
    imported_from      TEXT,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (name, term)
);

COMMENT ON TABLE pipeline.added_people IS 'kind: answer. A manual review. The people who speak but are on no Lok Sabha member list, to add to persons. Step: src/torko/identity/load_added_people.py.';
COMMENT ON TABLE pipeline.rajya_sabha_links IS 'kind: answer. A manual review. The rows of the Rajya Sabha list that are a person of persons already. Step: src/torko/identity/load_added_people.py.';
COMMENT ON TABLE pipeline.added_people_seats IS 'kind: answer. A manual review, from Wikipedia member lists, with a source link. The seat of an added person in a term. Step: src/torko/identity/load_added_people.py.';
