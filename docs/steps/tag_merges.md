# Near-duplicate tags

This folder holds the work on tags that mean the same thing. Torko reads the debate transcripts of the Lok Sabha, the lower house of India's parliament. Each speech gets tags from one tag list (`docs/steps/seed_tags.md` and `docs/steps/places.md`).

## The problem

Stage 5 of the tag pipeline (`docs/steps/linking.md`) links each entity name from a speech to one tag. A decision model gives a probability to each of about 20 candidate tags. The name links only when one tag gets 0.7 or more. When two tags mean the same thing, the model divides its vote between them. For example, a name gets 0.5 for `Rail Budget` and 0.4 for `Railway Budget`, and gets no tag.

## Where the data is

| What | Where | Who writes it |
|---|---|---|
| The mark of a model on each pair of tags | The table `pipeline.tag_pair_answers` | `src/torko/enrich/tags/split_vote_pairs.py ask` |
| The decision of a person on each `merge` mark, and the kept tag of a group | The table `pipeline.tag_merge_decisions` | `src/torko/enrich/tags/split_vote_pairs.py review-import` |
| The rules of the model | `prompts/tag_merges/merge_v2.md` (in git) | A person |
| The raw answers of a run, and the review files | `var/runs/tag_merges/` (git ignores it) | The script |

No step writes a file into git. Both tables only take new rows. A later decision about the same pair replaces the earlier one, and the earlier row stays in the record.

The marks: `merge` (one thing), `broad_narrow` (one tag is a part or a kind of the other), `related` (connected subjects that need two pages), and `different`.

The rule of the review: a merge must not make a tag more general than what the speeches say. A specific subject, for example "farmers' arrears", becomes a subject under a tag (`docs/steps/subjects.md`) or a new tag. It does not go into a broad tag.

## How to run

```bash
source .venv/bin/activate
set -a && source .env && set +a
python -m torko.enrich.tags.split_vote_pairs ask --dry-run                 # count the pairs with no mark, call no model
python -m torko.enrich.tags.split_vote_pairs ask --sample 50               # ask the LLM about 50 of them, store the marks
python -m torko.enrich.tags.split_vote_pairs review-export                 # write var/runs/tag_merges/review/open_<date>.tsv
python -m torko.enrich.tags.split_vote_pairs review-import var/runs/tag_merges/review/open_<date>.tsv --dry-run
python -m torko.enrich.tags.split_vote_pairs review-import var/runs/tag_merges/review/open_<date>.tsv
python -m torko.enrich.tags.apply_tag_merges --dry-run
```

`ask` finds the pairs of today. For each entity name without a tag, it reads the stored stage 5 answer and takes the two tags with the highest probability. It keeps the pair when the two probabilities together reach 0.7 and the second reaches 0.2 (`--min-sum`, `--min-second`). A pair with a merged tag is left out. Then it asks the LLM about each pair with no stored mark, 20 pairs in one call, and stores the checked marks. A run of more than 500 pairs stops, unless `--max-pairs` allows more.

`review-export` writes each `merge` mark that has no decision. For each line, fill the column `decision` with `merge` or `no`. For a merge, `tag_into` is the kept tag. It must be one of the two tags of the line. `new_name`, `new_type`, and `reason` can stay empty. A line with an empty `decision` is skipped, so it stays open.

`review-import` checks each line and stores the decisions in one transaction. It stops, and writes nothing, when a merge joins a group with no clear kept tag. Then add a line with the decision `target`, empty `tag_a` and `tag_b`, and the kept tag in `tag_into`.

`recheck` asks the LLM again about a sample of stored marks and prints the agreement. It writes no table. `--inputs FILE` reads the pairs from an old input file, because a merged tag has no pair today.

## Groups and kept tags

Merge rows can form chains and loops. For example, `Encroachment` merges into `Land Encroachment`, `Land Encroachment` merges into `Unauthorized Encroachments`, and `Unauthorized Encroachments` merges into `Encroachment`. All tags that the rows join form one group, and the whole group goes into one kept tag. `tag_merges.py` finds the groups:

- A group with exactly one tag that is never a `tag_from` keeps that tag.
- Any other group needs a `target` decision. It names the kept tag, an optional new name, and the reason. A target can also choose a kept tag that is not the end of a chain.

The first review (18 and 19 October 2026) accepted 185 merges and rejected 27. The 185 merges make 173 groups with 183 merged tags. Two tags (`SC&ST`, `CG Grants`) appear in two rows each.

## How to apply the merges

```bash
source .venv/bin/activate
set -a && source .env && set +a
python -m torko.enrich.tags.apply_tag_merges --dry-run
python -m torko.enrich.tags.apply_tag_merges
python -m torko.enrich.tags.embed_tags --task-type RETRIEVAL_DOCUMENT
python -m torko.enrich.tags.link_entities
```

`src/torko/enrich/tags/apply_tag_merges.py` calls no model. It writes these changes in one transaction:

- Each kept tag gets the names and aliases of its merged tags as aliases, and its new name or type.
- Each merged tag gets status `merged` and `merged_into` = the kept tag. The row stays.
- The links of entity names, the recognised-tag rows of `speech_items`, and the parents of subjects move to the kept tag.
- An entity name with no tag is decided again by stage 5 when two or more tags of one group together got 0.7 or more of its vote. The script clears `tag_set_version` of these names, so the next run of `src/torko/enrich/tags/link_entities.py` decides them again.

A second run changes nothing. `src/torko/enrich/tags/load_tags.py` applies the same groups to the rows of the tag lists, so a reload keeps the merges. Every step that offers tags as options skips the status `merged`.

After a merge, one speech can have two recognised-tag rows that point to one kept tag. Each row keeps its own relevance decision. A count per speech and tag must count each pair once.
