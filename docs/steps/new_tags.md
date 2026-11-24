# New tags

This folder holds the tags that Torko adds to its tag list from the speeches themselves. Torko reads the debate transcripts of the Lok Sabha, the lower house of India's parliament, and gives tags to each speech. The first tag list came from the keywords of sansad.in (`docs/steps/seed_tags.md`) and from the districts and constituencies (`docs/steps/places.md`). Some subjects that members discuss often had no tag in these lists.

## An example

The subject "Cyclone Ockhi" has 3 names and appears in more than 10 speeches of 3 or more debates. No tag of the list means the same thing. So the LLM proposes a new tag "Cyclone Ockhi", of type `topic`, in the domain "Disasters and Relief". A person accepts it, and the tag goes into the list.

## Where the data is

| What | Where | Who writes it |
|---|---|---|
| The answer of the LLM for each candidate subject | `pipeline.new_tag_answers` | `src/torko/enrich/tags/build_new_tags.py ask` |
| The decision of a person on each answer | `pipeline.new_tag_decisions` | `src/torko/enrich/tags/build_new_tags.py review-import` |
| The description of each new tag | `pipeline.new_tag_descriptions` | `src/torko/enrich/tags/build_new_tags.py describe` |
| The rules of the LLM | `prompts/new_tags/new_tag_v1.md` (in git) | A person |
| The raw answers of a run, and the review files | `var/runs/new_tags/` (git ignores it) | The script |

No step writes a file into git. The three tables only take new rows. For a subject, the newest decision wins. For a tag, the newest description wins.

A candidate is a subject with no parent tag, 10 or more speeches, and 3 or more debates. The LLM chooses one of four answers: `new` (a tag of its own, with a name, a type, and a domain), `existing` (one of the 5 nearest tags means the same thing), `general` (too general to help a reader), or `other` (not a subject). The decision of a person can also be `no`: the subject gets no tag.

## How to run

```bash
source .venv/bin/activate
set -a && source .env && set +a
python -m torko.enrich.tags.build_new_tags ask --dry-run          # count the candidates with no answer, call no model
python -m torko.enrich.tags.build_new_tags ask --sample 50        # ask the LLM about 50 of them, store the answers
python -m torko.enrich.tags.build_new_tags review-export          # write var/runs/new_tags/review/open_<date>.tsv
python -m torko.enrich.tags.build_new_tags review-import var/runs/new_tags/review/open_<date>.tsv --dry-run
python -m torko.enrich.tags.build_new_tags review-import var/runs/new_tags/review/open_<date>.tsv
python -m torko.enrich.tags.build_new_tags describe --dry-run     # count the new tags with no description
python -m torko.enrich.tags.build_new_tags describe               # ask the LLM for the missing descriptions
python -m torko.enrich.tags.build_new_tags check                  # build the list and print its problems, write nothing
python -m torko.enrich.tags.load_tags --dry-run
```

`ask` sends 20 subjects in one call. For each subject, it sends the label, the counts, up to 10 names with their speech counts, and the 5 nearest tags. The code checks each answer. An `existing` tag must be one of the 5 nearest tags. A `new` tag needs a name, a type, and a domain of the fixed lists. A run of more than 500 subjects stops, unless `--max` allows more.

In the review file, write `ok`, `edit`, or `no` in the column `review` of each line. For `edit`, change the columns `decision`, `tag`, `name`, `type`, `domain`, or `aliases`. A line with an empty `review` stays open. `review-import` stops, and writes nothing, when a line or the new tag list has a problem.

`describe` sends the tags in batches of 40. For each tag, it sends the name, type, domain, and up to 6 entity names of its subjects, so that the model can choose the right meaning of an ambiguous name.

The tag list stops with a list of problems when a tag has no type, no domain, no description, a type or domain that is not in use, two decisions with different values for one field, or a name that another tag list already uses. When two decisions propose one tag, the values of an edited decision win.

`recheck` asks the LLM again about a sample of reviewed subjects and prints the agreement. It writes no table. Each subject sees the tag list of the date of its old answer, so a tag that its own review made is not among its options.

`src/torko/enrich/tags/load_tags.py` loads the list as source `subjects_v1`, with status `reviewed`, because a manual review checked every row. After a load, embed the new tags (`src/torko/enrich/tags/embed_tags.py --task-type RETRIEVAL_DOCUMENT`), then run stage 5 (`src/torko/enrich/tags/link_entities.py`) and the parent step (`src/torko/enrich/subjects/subject_parents.py`) again. Stage 5 asks again about each name with no tag when the tag list grows. One such run cost about $4.
