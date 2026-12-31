# Torko

India's parliament publishes its debates, but the published data cannot answer simple questions such as "what has this member said about water?". Speaker IDs appear only on a member's first turn, and one ID can name two different ministers. Participant lists miss speakers, and Hindi text from before about 2009 is unreadable.

[Torko](https://torko.in) fixes these problems for 26 years of Lok Sabha debates. Journalists, researchers and citizens can search what was said, who said it, and how each member spoke on each bill. Torko links every speech to its official source, and it publishes its error rates on the [Method page](https://torko.in/method).

Torko reads more than 66,000 Lok Sabha debates, from October 1999 to the present day. A daily job adds the new debates. Torko finds which member of parliament spoke each turn, and it gives each speech its own subject tags. More than 2,100 members of the roster have at least one attributed turn.

You can search the debates, open a member and read every speech by that member, and open a subject to see who spoke about it and when.

![Search for "Kerala": the matching pages, the filters, and the speeches](docs/images/search.png)

## The problem

The official website [sansad.in](https://sansad.in/ls/debates/digitized) publishes each Lok Sabha debate as a separate web page. The archive starts with the 13th Lok Sabha, in 1999. This is a major improvement from erstwhile PDF-only versions of debates (available on [eparlib](https://elibrary.sansad.in/collections/b2770639-c57b-4ba3-a9f1-57761c60d195) site)

At first view, the data looks well structured and machine-readable. Each speaker has a unique identity number. Each debate lists the members who took part. A researcher could expect to list every intervention by one member.

A closer look shows four problems.

**1. The identity number appears only on a member's first turn in a debate.** Later turns carry only a printed name. The same person also appears under many spellings, for example `SHRI ADHIR RANJAN CHOWDHURY (BAHARAMPUR)`, `SHRI ADHIR RANJAN CHOWDHURY`, and `श्री अधीर रंजन चौधरी`.

**2. One number can name different ministers.** A minister who is not a Lok Sabha member gets a temporary number for one term. A later term gives the same number to a different person. For example, `10008` is Anbumani Ramadoss in LS14 (2004 to 2009) and Ravi Shankar Prasad in LS16 (2014 to 2019).

**3. The list of participants is incomplete.** There are numerous cases where interventions of a speaker are left untagged altogether. In this [2002 debate](https://sansad.in/ls/debates/view-debate?ls=13&session=11&dbslno=4930), Tarit Baran Topdar speaks 3 times. The list of participants does not include his name. So sansad.in does not link this debate to him. Torko finds all 3 turns and links them to him.

![Tarit Baran Topdar speaks, but the participant list omits him](docs/images/tarit-topdar-special-mention.png)

**4. Old Hindi text is unreadable.** Debates before about 2009 store Hindi in a pre-Unicode font inside the source HTML. The text shows as random Latin characters. See [this 2001 debate](https://sansad.in/ls/debates/view-debate?ls=13&session=7&dbslno=2890) for an example.

![Hindi text in the old font, as sansad.in shows it](docs/images/hindi-pre-unicode-example.png)

## What Torko does

- **Search.** Search every speech from 1999 to 2026 by its words and by its meaning. The best matches come first. A search in English also finds speeches in Hindi. Put text in quote marks to find an exact phrase. The results also show the places and the tags that the words name, and suggest related tags.
- **Filters.** Narrow the results by member, party, state, term, session, tag, subject, place, debate type, date, and speech length.
- **Members.** Open a member of parliament and read every speech by that member, with the subjects that the member raised most.
- **Tags.** Each speech of 99 or more words has a one-sentence summary and its own subject tags. A tag page shows when parliament discussed the subject, which parties and members spoke about it, and the more specific subjects under it.
- **Places.** Each district and each Lok Sabha constituency has a page. The page shows when members spoke about the place, and who spoke.
- **Sources.** Each speech links to its official source page on sansad.in.
- **New sittings the next day (behind a setting).** sansad.in publishes the HTML debate pages one to three months after a sitting. It publishes the uncorrected text as PDF files the day after the sitting. With `TORKO_DAILY_SOURCE=pdf` in `.env`, the daily job reads these PDF files into provisional debates: the Full Day PDF, or the hourly PDFs when no Full Day PDF exists yet. A day whose files change is read again, and the new version replaces the old one. The page of a provisional debate, speech or bill shows the sign "Uncorrected" with a "?" icon, and the source link goes to the PDF. While `TORKO_PDF_REVIEW=on`, each sitting waits for a manual review before the site shows it. The HTML of such a day is held back. The step that replaces the provisional debates with it is not built. The default is `html`: the job reads no PDF.

The site has eight pages: Home, Tag, Member, Speech, Debate, Place, Search, and Method. The Method page explains how Torko works and what it gets wrong.

## Terms used in this project

This table defines the terms that this project uses.

| Term                  | Meaning                                                                                                                                   | Example                                                          |
| --------------------- | ----------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------- |
| **Lok Sabha**         | The lower house of India's parliament.                                                                                                    |                                                                  |
| **Term**              | One elected Lok Sabha, about 5 years long. Torko covers the 13th to the 18th term.                                                        | LS17 = June 2019 to February 2024                                |
| **Session**           | One sitting period inside a term. A term has about 15 sessions.                                                                           | LS18, Session 7                                                  |
| **Debate**            | One item of business on one day. sansad.in publishes each debate as a separate page. <br><br>There can be multiple debates on a given day | "Papers laid on the Table", 17 April 2026                        |
| **Speaker label**     | The name text printed above a block of speech on the sansad.in website.                                                                   | `SHRI ADHIR RANJAN CHOWDHURY (BAHARAMPUR)`                       |
| **Member**            | A specific person who sat in the Lok Sabha. <br><br>Torko gives each member one permanent identity across all terms.                      | Adhir Ranjan Chowdhury                                           |
| **Member ID**         | The number that sansad.in gives each member. The number stays the same across terms.                                                      | `97`                                                             |
| **Turn**              | One unbroken block of text under one speaker label. A debate is a list of turns. A turn is the smallest unit of a debate.                 | One reply between two interruptions counts as a turn.            |
| **Speech**            | One continuous contribution by one member. We stitch together a member's turns across short interruptions to create a speech.             | A 90-minute reply with 40 interruptions is 1 speech and 41 turns |
| **Interjection**      | A short turn from another member inside someone's speech. A remark of 25 words or fewer does not end the speech.                          | "Sir, that is not correct."                                      |
| **Presiding officer** | The person in the chair, such as the Speaker or the Deputy Speaker. sansad.in prints the office, not the name.                            | `MR. SPEAKER`                                                    |
| **Attributed turn**   | A turn that Torko links to one member successfully.                                                                                       |                                                                  |
| **Unattributed turn** | A turn that Torko cannot link to one member conclusively. Torko leaves the name blank. It does not guess.                                 |                                                                  |
| **Debate category**   | The type of business that sansad.in assigns to each debate. There are 76 categories.                                                      | `MATTERS UNDER RULE-377`                                         |
| **sansad.in keyword** | A subject keyword that sansad.in attaches to a whole debate. 70.5% of debates have one or more keywords.                                  | `Coastal Areas`                                                  |
| **Tag**               | A subject in Torko's own vocabulary. Torko gives tags to each speech, not to a whole debate.                                              | `Road Construction`                                              |
| **Old-font Hindi**    | Hindi text in debates before about 2009, stored in a pre-Unicode font. It looks like broken Latin letters until Torko decodes it.         | `gÉÉÒ` = श्री                                                    |

## How it works

1. The reader fetches each debate from the sansad.in API.
2. Torko stores the raw HTML of the debate before it reads any text.
3. The reader extracts each speaking turn, finds the member, and writes the turn to PostgreSQL.
4. Torko groups the turns of one member into speeches.
5. The tag steps give each speech a summary and its tags. The section "How the tags work" below describes them.
6. A Flask API serves the data under `/api/`. A React site in `web/` shows the data.

Raw HTML is stored in the database before any text is parsed out of that HTML. Thus, a change to the parsing logic does not need new network requests. A full re-read of all the debates takes minutes, without any dependency on sansad.in.

Two reader files turn HTML into speaking turns. `debate_fetch.py` reads the recent format, used from the 15th to the 18th Lok Sabha. `debate_fetch_legacy.py` reads the old format, used in the 13th and 14th Lok Sabha. Torko detects the correct reader on its own, for each debate.

### Tools

| Part | Tools |
|---|---|
| Data and API | Python, PostgreSQL with the `pgvector` and `pg_trgm` extensions, SQLAlchemy Core, Flask |
| Site | React, React Router, Vite |
| Tag steps | An LLM writes the summaries and the candidate subjects. A decision model checks each candidate and each link. Embeddings find the nearest tags. |
| Tests | pytest for Python, Vitest and Testing Library for the site |

A decision model is a model that cannot write free text. It picks from a fixed set of answers and gives a probability for each answer. Torko uses these probabilities to keep a tag only when the model is confident.

The API description is at `/api/openapi.json`, and an interactive page is at `/api/docs/`. Both addresses exist only when `API_DOCS=true` is in `.env`. The default is off, so the public site does not show them.

`/sitemap.xml` lists the pages that search engines may index: Home, Method, each party with members, each member with speeches, each place with at least 10 speeches, and the 250 tags with the most speeches. Speech and debate pages are not in it, because a rebuild of the database gives them new ids.

`/robots.txt` lets search engines read the site, and `/api/` too, because each page reads its data there. It blocks the Search and Your MP pages, and the call that can use a paid model (`/api/search`). It blocks the crawlers that collect training data for AI models. It allows the agents of AI search tools, because they link to the page. The rules are in `robots.py`. robots.txt is a request, not a lock.

## Two engineering problems

**Problem 1: the disguised Hindi font.** Old pages store Hindi text in a font that predates Unicode, the modern standard for text encoding. The stored bytes look like broken Latin characters, for example `gÉÉÒ`. A reader that ignores this stores meaningless text while it reports success. Torko builds a character map to convert the bytes into real Hindi text. Torko also builds a detector. The detector decides whether the conversion should run. The detector matters because one early version of the fix once converted correct Hindi text into damaged text.

The character map does not fix all of the text. In 1,413 turns of the 13th Lok Sabha, most Hindi words stayed unreadable. We repaired these turns with the help of an LLM and a manual review. The repairs also showed that 1,177 of these turns held the speech of more than one person, so we split them into one turn for each speaker. The repaired turns are in [`data/turn_text_repairs.tsv`](data/turn_text_repairs.tsv), and a rebuild applies them again.

**Problem 2: one identity across 26 years.** The same person must carry one identity across all 6 parliament terms Torko covers. The source gives a stable identity number only on a speaker's first turn in each debate. Later turns carry just a printed name. Torko carries the identity number forward to later turns by comparing the printed names. Torko records no name when two different people could match the same printed name. A gap is safer than a wrong name.

Torko links all three spellings of Adhir Ranjan Chowdhury's name from the earlier example to one person record. That single record holds 861 debates and 2,397 interventions. It holds 552,048 words in total. The record spans 5 parliament terms, from 1999 to 2024.

## How the tags work

sansad.in attaches keywords to a whole debate, not to one speech. One large debate can carry 59 keywords, and most of them do not apply to any one speech in it. Some subjects have no keyword at all. For example, members discuss jallikattu in 26 debates, but only 1 of these debates has a keyword for it. So Torko gives each speech its own tags.

**The tag list.** The list starts from the sansad.in keywords that appear in 2 or more debates. LLM steps and a manual review merged the keywords that mean the same thing, for example `Rail Budget` and `Railway Budget`. Torko adds a tag for each district and each Lok Sabha constituency. It also adds a tag for each specific subject that members discuss often and that no keyword names. The list has about 7,200 tags. Each tag has an embedding, which is a list of numbers that represents the meaning of a text.

**The tags of a speech.** For each speech of 99 or more words with a known member, an LLM writes a one-sentence summary. The LLM also lists the topics and the named entities in the speech. Two more sources add candidates: a dictionary that finds known names in the text, and the tags nearest to the summary in meaning. A decision model checks each candidate against the speech and keeps only the real subjects. Then each kept name links to one tag, or to no tag. Torko keeps a tag only when the model is confident, because a wrong tag is worse than no tag.

**Subjects under a tag.** A broad tag such as `Arrears` holds many specific subjects, for example the arrears of sugarcane farmers and wage arrears. Torko groups the names that mean the same thing into one subject, so a broad tag loses no detail. An LLM decides which close groups are one subject. Distance in meaning alone cannot do this, because "Sugarcane pricing" sits next to "Sugarcane arrears". A decision model then chooses the parent tag of each subject. About 13,000 of the 22,000 subjects have a parent. The other subjects have no parent, because a wrong parent is worse than none. A search for "arrears" finds the tag with all its subjects. A search for "farmers arrears" finds the one subject.

Torko records which model produced each tag, and on which date.
## The numbers covered in the project

The numbers are approximate. A daily job adds new debates, so each count increases over time. The site shows the exact counts.

| Metric                                            | Value                                                                             |
| ------------------------------------------------- | --------------------------------------------------------------------------------- |
| Debates                                           | More than 66,000                                                                  |
| Date range                                        | From 20 October 1999 to the present day                                           |
| Parliament terms                                  | 6 (the 13th to the 18th Lok Sabha)                                                |
| Speaking turns                                    | More than 530,000                                                                 |
| Stitched speeches                                 | More than 175,000                                                                 |
| Members in the loaded roster                      | About 2,200                                                                       |
| Members with at least one attributed turn         | More than 2,100 of the roster, and about 70 people with no roster entry           |
| Total words                                       | More than 77 million                                                              |
| Words linked to a named person                    | About 90% of the total words                                                      |
| Turns with no identified speaker (chair excluded) | About 67,000                                                                      |
| Speeches of 100 words or more with a named person | More than 115,000                                                                 |
| Debate categories                                 | More than 75                                                                      |
| sansad.in keywords                                | About 7,000 distinct keywords, on about 70% of debates                            |
| Average speech length                             | About 400 words                                                                   |
| Longest single speech                             | About 20,500 words                                                                |
| Debates per term                                  | LS13: 7,616. LS14: 11,027. LS15: 11,216. LS16: 15,831. LS17: 13,272. LS18: more than 7,300 (the term continues). |

## Known limits

1. Torko finds no speaker name for about 67,000 turns. The site marks these turns as unattributed.
2. The party shown for a speech is the member's party on the date of the debate. It comes from the Wikipedia list of members of each term, from sansad.in, and from a manual review. A change of party inside a term shows from its date only when it is a formal event, such as a by-election, a recognised split, or an expulsion. Changes that no source records are not shown. See [`data/party_history`](data/party_history/README.md).
3. Most people who speak with no Lok Sabha seat in a term, such as ministers from the Rajya Sabha, have no party in that term. So a filter on one party does not show their speeches. An exception remains: 56 older (person, term) pairs still show the party of the person's last Lok Sabha term.
4. A provisional debate from the uncorrected PDF is not the final record. Its text is uncorrected, and Torko finds the speaker from the printed label only, so more words have no person. On 30 November and 1 December 2026, 13% and 15% of the words of the provisional debates had no person, against 10% of the words of all HTML debates. Both counts include the turns of the chair. Question Hour is not written. A PDF section is not the same unit as an HTML debate: one bill debate can be in two or three sections.
5. Torko does not read about 13.6% of the source text. The loss is 32.5% in the 13th Lok Sabha and about 3% in recent terms. Charts over time will therefore show too little activity in the early years.

   <details>
   <summary>Why?</summary>

   Each reader collects text only from paragraph tags (`<p>`). Many source pages have broken HTML. A `<p>` tag opens but never closes. The HTML library then closes that tag early. The rest of the speech sits outside any paragraph, under a `<font>` tag or directly under `<body>`. The readers do not look there, so that text is lost.

   </details>

## Run it

You need Python 3, Docker, and Node.js 22.

### 1. Install

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev,subjects]'      # or: make install
cd web && npm install && cd ..
```

Copy the example environment file and set a database password.

```bash
cp .env.example .env
```

Start the database.

```bash
docker compose up -d
```

### 2. Load the data

The database starts empty. Run these four commands one time, in this order. `make rebuild-empty-db` runs the same steps, and it refuses a database that already holds speeches.

```bash
python -m torko.identity.load_roster
python -u -m torko.ingest.import_debates
python -u -m torko.ingest.populate_turns
python -u -m torko.ingest.populate_speeches
```

1. The first script loads the member roster from the sansad.in API.
2. The second script downloads all the debates. This step takes under one hour with the default 6 workers.
3. The third script reads the stored HTML and writes the speaking turns.
4. The fourth script groups the turns into speeches.

The tag steps are in `src/torko/enrich/`. Each step needs an LLM key in `.env`. Each step has a page in `docs/steps/` with its commands. `make help` lists the run targets. `make daily` runs the daily update on the new debates: it fetches them, and it takes each new debate through each step in order. Each paid step stops before its first call when its token estimate is above its limit in `config/token_limits.toml`. The LLM calls of `make daily` use the `flex` tier of the provider: half the price, and slower answers. A step that gets no `flex` answer for 30 minutes pays the standard price. The end of each run prints the tokens of each step and price tier.

### 3. Start the site

Build the site, then start the server.

```bash
cd web && npm run build && cd ..
set -a && source .env && set +a && python -m torko.web.server
```

Open http://localhost:5050/. The address `/` opens the Home page.

The server runs in Flask debug mode by default. The debug mode lets a visitor run code on your machine. On any server that other people can reach, set `FLASK_DEBUG=false` in `.env`.

The site reads three more values from `.env` when Vite builds it. `VITE_SITE_URL` is the public address of the site. `VITE_CONTACT_EMAIL` is the address for the "Report a wrong tag" link. `VITE_CF_ANALYTICS_TOKEN` is the token of Cloudflare Web Analytics. The site counts visits only when the token is set and the page runs on the host of `VITE_SITE_URL`. Change all three values when you run your own copy.

For development, run the server and Vite at the same time. Vite reloads a page when a file changes. See [`web/README.md`](web/README.md).

```bash
cd web && npm run dev
```

### Read one debate from the command line

```bash
python -m torko.ingest.debate_fetch --loksabha 18 --session 3 --dbslno 1758
python -m torko.ingest.debate_fetch_legacy --loksabha 13 --session 14 --dbslno 7793
```

Add the `--summary-only` flag to hide the per-turn previews.

## The data model

The database is one PostgreSQL database with three schemas. A schema is a named folder of tables. The line between the schemas is "who reads the table".

| Schema | What it holds | The site user `torko_web` |
|---|---|---|
| `pipeline` | The work area of the build steps: the raw model answers, the candidates, the name vectors, and the answer tables of the subject steps. Only the scripts read these tables. | No right. |
| `app` | Each table and view that the public site reads: members, debates, speeches, turns, tags, subjects, bills, and stances. | Reads. Writes nothing. |
| `live` | `query_vectors`: the vector of each search text, which the site adds while it runs. | Reads and writes. |

Three tables hold rows that the site needs and columns that it does not need. The site reads them through views in `app`. A view is a stored query with a name. It holds no rows, so no second copy of a fact exists.

| View | Reads | Gives |
|---|---|---|
| `app.speech_item_list` | `pipeline.speech_items` | The kept items of each speech, with no judge answers and no raw model output. |
| `app.entity_name_list` | `pipeline.entity_names` | Each entity name and its link to a tag, with no name vector. |
| `app.speech_summaries` | `pipeline.speech_extractions` | The summary and the language of each speech. |

Each table has a comment that starts with its kind: `source` (fetched from an outside source), `answer` (a model answer or a manual decision, which costs money or a review to make again), `built` (a script builds it at no model cost, and the comment names the script), `site state`, `job state` (the record of the daily update job: its runs, and the stage of each new debate), or `view`. A test fails when a table has no kind, or when a built table names a script that does not exist. A second test calls each API route as the site user, so a page that reads a `pipeline` table fails the tests.

**Where the data lives.** Git holds the code, the prompts, and the test sets. The database holds all data, also the decisions of each manual review. A list that was made one time outside the code can also go into the database, for example a list of speaker names that a review matched to members. Each row of such a list says how the list was made and checked, in a column `source` or `imported_from`. The same checks apply to such a row as to a model answer. How the list was made is not a part of this project.

`db/init/15-schemas.sql` holds the whole layout. Set `TORKO_WEB_PASSWORD` in `.env` before the first start of the database. To read the comments:

```bash
psql -c "SELECT n.nspname, c.relname, obj_description(c.oid, 'pg_class') FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname IN ('pipeline', 'app', 'live') AND c.relkind IN ('r', 'v', 'm') ORDER BY 1, 2"
```

## Folders

| Path | Holds |
|---|---|
| `src/torko/` | The Python package. Each step runs as a module, for example `python -m torko.enrich.tags.judge_items`. |
| `src/torko/ingest/` | The readers of the debates, the name matching, and the import steps. |
| `src/torko/identity/` | The members, the parties, and the names of unnamed speakers. |
| `src/torko/enrich/` | The paid steps and their helpers: summaries, tags, subjects, bills, stance, and arguments. |
| `src/torko/llm/`, `src/torko/db/` | The model clients and the database access. |
| `src/torko/web/` | The web server, and in `pages/` the data of each page under `/api/`. |
| `prompts/` | The prompt of each LLM step, one file for each version. A used prompt file is never changed. |
| `evals/` | The test sets and the hand-checked samples that measure a step or a model. |
| `data/` | Hand-made inputs: the tag lists, the text repairs, the Home page samples, and the saved party pages. |
| `docs/steps/` | One page for each tag step: what it does, its inputs, and its commands. |
| `var/` | Everything that a run writes: review files, raw model answers, and the prebuilt API answers. Git ignores it. |
| `config/` | The token limit of each paid step for one run. |
| `Makefile` | The run order: the daily update, its stages, and the rebuild of a new database. |
| `db/init/` | The SQL that creates the database tables. `15-schemas.sql` puts each table in its schema. |
| `web/` | The public site (React). |
| `tests/` | The Python tests. `tests/data/` holds frozen real cases. |

## Next steps

**1. Semantic search.** Today, search matches exact words. The next step after tags is search by meaning. A query such as "water scarcity in rural districts" will also find speeches that use other words for the same idea. Each speech of 100 words or more will be converted into an embedding. There are 97,043 such speeches. PostgreSQL will store the embeddings with the `pgvector` extension. One query will combine meaning, exact words, and filters such as party and year. Each result will link to the official source.

**2. Bills, then the stance of each speech.** Torko will link each government-bill debate to the bill or bills that the House considered in it. There are 2,381 such debates. An LLM reads the start and the end of each debate. It copies each bill name from the text, and it writes 2 or 3 sentences on what the bill does. A script then checks each name and each year against the text. A name that is not in the text is not kept. In the uncorrected PDF text, the bill names are often in Hindi. There, an LLM picks the bills from the official list of sansad.in that were open on that day, and a decision model must pick the same bill with no hint. The next step uses the bill summary as context to find whether each speech is for or against its bill. `tags/bills/README.md` describes the step and its first results.

**Bill pages.** Each bill has a page at `/bill/<id>`. The page shows what the bill does, where the members stood, the stance by party, the reasons for and against, and sample speeches for each stance. The samples are the clearest cases: speeches by members whose stance on the bill is the same as the speech, with no point on the other side, and the most points on their own side first. The page `/bills` lists every bill with a debate. It has a find box, a chart of each bill by year and by the share of members who spoke against it, three short lists, and the full list. Search shows the matching bills first. A spoken stance is not a vote. When fewer than 5 members spoke on a bill, the page shows no charts. It shows the summary and every speech, in the order of the debate. The reasons come from the points of each speech. An LLM writes down each point that a speech makes for or against its bill, with a quote. A script keeps only the points whose quote is in the speech text: 28,454 of 31,581 points. A second LLM call puts the points of one bill and one side into reasons, each with a short neutral label. One call over a long list can leave two reasons that say the same thing in other words. So a side with 5 reasons or more gets a third call, which joins such reasons. Only the joined reasons are stored. The page orders the reasons by the number of identified members who gave them, and it shows the quotes of each reason. A reason that only one member gave is a point of that member, not a reason of the House. When a side has 4 or more reasons that 2 or more members gave, the page puts such points in one last row of that side, "Points supported by a single member". Otherwise, the side shows each such point as a reason of its own. A filter by stance on the full speech list of a bill is not built yet.

**Ideas we may explore after these steps.** We may pick the following based on what the first two steps show.

- **Connections between topics and members.** Torko already records which member spoke in which debate, and who interrupted whom. Speech-level tags will add a new layer to these links. Then Torko can answer questions such as "Which members raised both coastal erosion and cyclone relief?"

- **Questions in plain language.** Torko tried this from 2026-11-06 to 2026-11-10. Rules, and an LLM for Hindi, read a question of 3 or more words as filters. Two tags were joined with AND, so a question often gave 0 results. Exact name matches also missed close tags: "government officials" never found the tag Government Employees. The word search did better, so the question reader was removed. Search now suggests the tags that are near the words in meaning, as chips that the user can choose.

- **Your MP from any place.** A reader types a seat, a state, a town, a PIN code or a region such as "central India". Torko lists the MPs who represent it, and what each one speaks about. This needs new data: a table from PIN codes and districts to Lok Sabha seats.

- **Topics over time.** Charts that show how often parliament discussed a topic in each session, and which members led the discussion.

- **Better source data.** Read the text that Torko misses today, find the changes of party in earlier terms that no source records, and record who chaired each sitting.

## Tests

The tests run with no network access. A few Python tests read the local database, so load `.env` first.

```bash
set -a && source .env && set +a && python3 -m pytest
cd web && npm test
```

There are 1,063 Python tests and 256 site tests.

## Licence

The [MIT licence](LICENSE) covers the source code only. It does not cover the files in `data/` and `evals/`, or the data on [torko.in](https://torko.in). Some of this data comes from other sources. The debate text and the member records come from sansad.in.
