-- The inputs of the party history: the hand-made facts about members, and the lookup lists. Eight tables in the
-- schema pipeline. The site reads none of them. This file runs after 15-schemas.sql, so it creates each table in
-- its schema by name.
--
-- src/torko/identity/build_party_history.py reads party_codes and party_manual. src/torko/identity/load_party_history.py reads the others,
-- and writes app.parties, app.states, and app.speakers. src/torko/identity/build_party_colours.py writes party_colours.
-- The rows with imported_from set came one time from the files of data/party_history/.
-- An empty text value is NULL. The scripts read NULL as an empty text.
--
-- Each row of the five tables of facts about members (party_manual, party_events, party_changes, non_member_parties,
-- manual_states) must say where its fact came from. A CHECK refuses a row with no source. The three lookup lists
-- (party_codes, state_names, party_colours) map a name to a name, so they need no source.
--
-- term is a Lok Sabha term. mpsno is the member code of sansad.in (app.persons.sansad_id).

-- party_codes: a Wikipedia party name that sansad.in cannot map, and its party code. A NULL code means that the
-- party is not known.
CREATE TABLE IF NOT EXISTS pipeline.party_codes (
    id             BIGINT  GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    wiki_party     TEXT    NOT NULL UNIQUE CHECK (wiki_party <> ''),
    code           TEXT,
    note           TEXT,
    imported_from  TEXT,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- state_names: each spelling of a state in the sources, and the one fixed name of app.states for it. A NULL state
-- means no state, for example "Nominated".
CREATE TABLE IF NOT EXISTS pipeline.state_names (
    id             BIGINT  GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    spelling       TEXT    NOT NULL UNIQUE CHECK (spelling <> ''),
    state          TEXT,
    note           TEXT,
    imported_from  TEXT,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- party_colours: the colour of each party code, from the legends of the Wikipedia member lists. A party with two
-- colours takes the colour of the latest term. src/torko/identity/build_party_colours.py replaces all rows.
CREATE TABLE IF NOT EXISTS pipeline.party_colours (
    id             BIGINT  GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code           TEXT    NOT NULL UNIQUE,
    colour         TEXT    NOT NULL CHECK (colour ~ '^#[0-9A-Fa-f]{6}$'),
    wiki_article   TEXT    NOT NULL,
    term           SMALLINT NOT NULL,
    imported_from  TEXT,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- party_manual: a (member, term) pair that has no party after all rules of the build. A row with a party replaces
-- the result of the build for that pair. last_term, turns, words, and why are a record of the review.
CREATE TABLE IF NOT EXISTS pipeline.party_manual (
    id             BIGINT  GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    term           SMALLINT NOT NULL,
    mpsno          INTEGER NOT NULL,
    name           TEXT    NOT NULL,
    last_term      SMALLINT,
    turns          INTEGER,
    words          INTEGER,
    why            TEXT,
    party          TEXT,
    constituency   TEXT,
    source_url     TEXT    NOT NULL CHECK (source_url LIKE 'https://%'),
    note           TEXT,
    imported_from  TEXT,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (term, mpsno)
);

-- party_events: the party at the election where a source was wrong (kind election, no date), or a formal change of
-- party inside a term from effective_from (by-election, split, merger, or expulsion).
CREATE TABLE IF NOT EXISTS pipeline.party_events (
    id              BIGINT  GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    term            SMALLINT NOT NULL,
    mpsno           INTEGER NOT NULL,
    name            TEXT    NOT NULL,
    effective_from  DATE,
    party           TEXT    NOT NULL,
    constituency    TEXT,
    kind            TEXT    NOT NULL CHECK (kind IN ('election', 'by-election', 'split', 'merger', 'expulsion')),
    source          TEXT    NOT NULL CHECK (source <> ''),
    note            TEXT,
    imported_from   TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK ((kind = 'election') = (effective_from IS NULL))
);

-- party_changes: each change of party inside a term that the Wikipedia notes show. No script reads it. It is the
-- record from which the manual review chose the rows of party_events. date is NULL when no note gives one.
-- wiki_note is the source: the text of the Wikipedia note.
CREATE TABLE IF NOT EXISTS pipeline.party_changes (
    id             BIGINT  GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    term           SMALLINT NOT NULL,
    mpsno          INTEGER NOT NULL,
    name           TEXT    NOT NULL,
    seat           TEXT,
    from_party     TEXT,
    to_party       TEXT,
    date           DATE,
    date_source    TEXT,
    kind           TEXT,
    wiki_note      TEXT    NOT NULL,
    review         TEXT,
    imported_from  TEXT,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- non_member_parties: the party of a speaker who has no Lok Sabha seat in the term, for example a Rajya Sabha
-- minister. note is the source: it says why the party is true.
CREATE TABLE IF NOT EXISTS pipeline.non_member_parties (
    id             BIGINT  GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    term           SMALLINT NOT NULL,
    mpsno          INTEGER NOT NULL,
    name           TEXT    NOT NULL,
    party          TEXT    NOT NULL,
    note           TEXT    NOT NULL CHECK (note <> ''),
    imported_from  TEXT,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (term, mpsno)
);

-- manual_states: a (member, term) pair that gets no state from the build or from sansad.in. A row with a state (a
-- spelling of state_names) replaces the state of every app.speakers row of that pair. A NULL state changes nothing.
-- A row with a state needs a source_url. A row with no state needs a source_url or a note that says why.
CREATE TABLE IF NOT EXISTS pipeline.manual_states (
    id               BIGINT  GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    term             SMALLINT NOT NULL,
    mpsno            INTEGER NOT NULL,
    name             TEXT    NOT NULL,
    constituency     TEXT,
    speakers_source  TEXT,
    state            TEXT,
    source_url       TEXT    CHECK (source_url LIKE 'https://%'),
    note             TEXT,
    imported_from    TEXT,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (term, mpsno),
    CHECK (state IS NULL OR source_url IS NOT NULL),
    CHECK (source_url IS NOT NULL OR note IS NOT NULL)
);

COMMENT ON TABLE pipeline.party_codes IS 'kind: answer. A manual review. A Wikipedia party name and its party code. Step: src/torko/identity/build_party_history.py.';
COMMENT ON TABLE pipeline.state_names IS 'kind: answer. A manual review. Each spelling of a state and its fixed name. Step: src/torko/identity/load_party_history.py.';
COMMENT ON TABLE pipeline.party_colours IS 'kind: built. From the legends of the Wikipedia member lists. The colour of each party. Step: src/torko/identity/build_party_colours.py.';
COMMENT ON TABLE pipeline.party_manual IS 'kind: answer. A manual review, with a source link. The party of a (member, term) pair that the build cannot match. Step: src/torko/identity/build_party_history.py.';
COMMENT ON TABLE pipeline.party_events IS 'kind: answer. A manual review. The party at the election where a source was wrong, and the formal changes of party with a date. Step: src/torko/identity/load_party_history.py.';
COMMENT ON TABLE pipeline.party_changes IS 'kind: source. From the Wikipedia notes. Each change of party inside a term, the record behind party_events. No step reads it.';
COMMENT ON TABLE pipeline.non_member_parties IS 'kind: answer. A manual review. The party of a speaker with no Lok Sabha seat in the term. Step: src/torko/identity/load_party_history.py.';
COMMENT ON TABLE pipeline.manual_states IS 'kind: answer. A manual review, with a source link. The state of a (member, term) pair with no state from the sources. Step: src/torko/identity/load_party_history.py.';
