# Party history

This step gives each member a party and a constituency for each Lok Sabha term, from the 13th to the 18th. sansad.in gives only the party of the last term of a member. This step adds the party of each earlier term. It writes `speakers.party_id` and the table `parties`.

## How to run

Run from the repo root.

```bash
python3 -I src/torko/identity/fetch_party_sources.py       # network: writes raw/
python3 -I src/torko/identity/build_party_history.py       # no network, reads two pipeline tables: writes results/
python -m torko.identity.build_party_colours          # no network: replaces the rows of pipeline.party_colours
python -m torko.identity.load_party_history           # database: one speakers row for each (member, term)
```

Only `build_party_colours.py` has a flag: `--dry-run` counts the colours and writes nothing. The build, the colour step, and the loader need the database settings from `.env`. Each run of the loader first resets the last-term rows to the sansad.in values, then applies the rows of `pipeline.party_events`. Each step stops before any write when one of its input tables is empty.

## Files

| Path | What it is |
|---|---|
| `raw/sansad_ls<N>.json` | Members of term N from `sansad.in/api_ls/member?loksabha=N`, with the member code. Its party and constituency are for the last term, not for term N. |
| `raw/wiki_ls<N>.html` | Wikipedia "List of members of the Nth Lok Sabha": seat, member, and party. The first line holds the page revision id. |
| `raw/wiki_redirects.json` | Wikipedia link title to article title. |
| `results/speaker_terms.tsv` | One row for each (member, term) pair on the sansad.in lists. |
| `results/report.md` | The counts of the build. |
| `results/rejects.tsv` | The pairs that the matcher refused. |
| `results/last_term_disagreements.tsv` | The last terms where sansad.in and Wikipedia give different parties. It has an empty `review` column. |

### The input tables

The hand-made facts and the lookup lists are tables in the schema `pipeline` of the database (`db/init/21-party-sources.sql`). They are not files. The database is the master copy. Until 24 November 2026 they were eight TSV files in this folder. The git history keeps those files. An empty value is NULL in a table.

To add or correct a fact, add or change a row in its table with SQL, and give a source. Then run the build and the loader again.

Each row of the five tables of facts about members must say where its fact came from. The database refuses a row with no source. `party_manual` needs a `source_url` (a `https://` link). `party_events` needs a `source`. `party_changes` needs its `wiki_note`. `non_member_parties` needs a `note`. A `manual_states` row with a state needs a `source_url`, and a row with no state needs a `source_url` or a `note`. The three lookup lists (`party_codes`, `state_names`, `party_colours`) map a name to a name, so they need no source.

- `pipeline.party_codes`: `wiki_party`, `code`, `note`. It maps a Wikipedia party name that sansad.in cannot map to a party code. A NULL code means that the party is not known.
- `pipeline.party_changes`: `term`, `mpsno`, `name`, `seat`, `from_party`, `to_party`, `date`, `date_source`, `kind`, `wiki_note`, `review`. Each change of party inside a term. It came once from the Wikipedia notes. No script reads it. It is the record from which the manual review chose the rows of `party_events`. Use a Wikipedia date only when you confirmed it.
- `pipeline.party_events`: `term`, `mpsno`, `name`, `effective_from`, `party`, `constituency`, `kind`, `source`, `note`. The loader reads it. A row of kind `election` has no date and gives the party at the election where a source was wrong. Other rows are formal changes inside a term with a date: by-election, split, merger, or expulsion.
- `pipeline.party_manual`: `term`, `mpsno`, `name`, `last_term`, `turns`, `words`, `why`, `party`, `constituency`, `source_url`, `note`. The (member, term) pairs that have no party after all rules. Fill `party` with a known party code and give a source link. The build refuses an unknown code.
- `pipeline.non_member_parties`: `term`, `mpsno`, `name`, `party`, `note`. The party of a speaker who is not a Lok Sabha member in the term, for example a Rajya Sabha minister.
- `pipeline.party_colours`: `code`, `colour`, `wiki_article`, `term`. The colour of each party, from the legends of the Wikipedia member lists. `src/torko/identity/build_party_colours.py` replaces all its rows. A party with two colours takes the colour of the latest term. The loader writes it to `parties.colour`, and refuses an unknown code or a colour that is not `#RRGGBB`. A party with no row gets no colour.
- `pipeline.state_names`: `spelling`, `state`, `note`. Each spelling of a state in the sources, and the one fixed name for it. The loader writes one row to the table `states` for each fixed name, and refuses a spelling that is not in the table. A NULL `state` means no state, for example "Nominated". A renamed state keeps one name (Orissa is Odisha). A state with a different area has its own name (Ladakh).
- `pipeline.manual_states`: `term`, `mpsno`, `name`, `constituency`, `speakers_source`, `state`, `source_url`, `note`. The (member, term) pairs that get no state from `speaker_terms.tsv` or from sansad.in. Fill `state` with a spelling from `state_names`, and give a source link. The loader reads this table last. A filled `state` replaces the state of every row of that pair. A NULL `state` changes nothing, so the state stays empty. The table has one row for each pair at most.

## How a member is matched to a Wikipedia row

1. The matcher compares names only inside one term.
2. A pair is kept only when each side is the single best candidate of the other. A tie keeps nothing.
3. In the last term, sansad.in knows the seat. A pair in a different seat is never kept.
4. One Wikipedia article is one person. If an article matches two member codes, only the matches with a confirmed seat stay.
5. A member with one article in other terms takes the free row with that article.
6. In the last term, a member takes the only free row in the sansad.in seat. The two names must share one word that is not a common name word, such as Singh or Kumar.
7. The article fill runs again with the articles that the seat fill found.
8. A row of `pipeline.party_manual` with a party replaces the result for that pair.

The column `method` records the rule: `name+seat`, `name`, `article`, `seat`, or `manual`.

## Rules for the data

- **The party follows the House record, with dates.** Each (member, term) has a first row from the first day of the term. A formal event in `pipeline.party_events` adds a row from its date. A member who only works for another party keeps the party of the House record. A suspension changes nothing.
- **A speech takes the row that is true on the date of its debate.** The view `speaker_periods` gives each row the date on which the next row starts.
- **A change after the last sitting of a term affects no speech.**
- **The constituency is for matching and display only.** Do not join on it, group by it, or compare it across terms. The spellings differ and the seat boundaries changed.
- **A miss is acceptable. A wrong person is not.** A member with no match gets a row with no party and the source `sansad-term-list`.
- **A speaker with no Lok Sabha seat in the term keeps the last-term party.** The loader adds a row with the source `last-term-fallback` and no constituency, unless `pipeline.non_member_parties` gives a party.
