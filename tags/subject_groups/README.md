# Subject groups (prototype)

This folder holds a read-only prototype. Torko gives tags to speeches of the Lok Sabha, the lower house of India's parliament. A broad tag such as `Arrears` holds many specific subjects, for example sugarcane farmers' arrears and wage arrears. This prototype finds those specific subjects as groups of similar entity names.

An entity name is a name that an LLM took from a speech, for example "Sugarcane farmers' dues". Each name has a vector in `entity_names.embedding_query`. Some names link to a tag and some do not.

## How to run

```bash
source .venv/bin/activate
set -a && source .env && set +a
python3 scripts/subject_groups.py
```

The script needs numpy. numpy is not in `requirements.txt`, because only this prototype uses it. Install it with `pip install numpy`. The script reads the database only. It calls no model and writes nothing to the database. 

## What the script does

1. It reads every entity name with a vector and at least one kept item of source `llm` or `dictionary`. It skips the types `place` and `person`, because the vectors of different towns or people can be close.
2. It finds the 15 nearest names of each name, with an exact cosine search in numpy.
3. It joins two names when each is in the list of the other and the distance is below d (default 0.10).
4. It joins these pairs into groups. A group above 15 names splits again with a smaller d.
5. For each group, it writes the counts, a label (the name with the most speeches), and a vote parent (the tag with the most speeches among the linked names). The vote parent is only a first guess for review files. The parent in the database comes from the decision model (see "Parent tags" below).

## Outputs

- `results/groups_v1.tsv`: every group of 2 or more names, at d = 0.10.
- `results/groups_d0.08.tsv`, `results/groups_d0.10.tsv`, `results/groups_d0.14.tsv`: the same at three values of d, for comparison.
- `results/review_tags_v1.md`: the subjects under the 30 tags with the most linked names.
- `results/review_untagged_v1.md`: the 50 largest groups with no linked name. These are candidates for new tags.

## Choosing the settings

`scripts/subject_groups_eval.py` checks the settings. `--prepare` draws name pairs from each distance band for a blind manual label (`same` or `different` subject). `--sweep` scores each combination of neighbours, distance limit, and group-size limit on the labelled pairs. The defaults d = 0.10 and a limit of 15 come from this check. The labels and the score table stay in `eval/`, outside git.

## Joining small groups

`scripts/subject_join.py` joins small groups that are one subject. A unit is a group, or a single name with 2 or more speeches. `candidates` pairs each unit with its nearest units by the distance of their centres. `ask` asks the LLM whether the two units of each pair are one subject, and stores the answer. `subjects` joins the units of every `same` answer and writes `results/subjects_v1.tsv`. It never joins across a pair with a `different` answer.

The answers are in the database table `subject_pair_answers`. Each row holds the entity name IDs of the two units, the question (`join` or `chain`), the decision (`same` or `different`), the confidence, the model, and the prompt version. A later run of `candidates` makes new pair IDs, but the name IDs stay, so each stored answer stays in use. The table only takes new rows. No program changes or deletes a row. When the rows of one pair disagree, `different` wins.

```bash
source .venv/bin/activate && set -a && source .env && set +a
python3 scripts/subject_join.py candidates --cache <units.pkl>
python3 scripts/subject_join.py ask --cache <units.pkl> --run 2026-12 --dry-run      # the counts, no model call
python3 scripts/subject_join.py ask --cache <units.pkl> --run 2026-12 --sample 50    # a first small run
python3 scripts/subject_join.py ask --cache <units.pkl> --run 2026-12                # all pairs with no answer
python3 scripts/subject_join.py subjects --cache <units.pkl>
```

`ask` asks only the pairs with no stored answer. It keeps the raw answers in `runs/<name>/answers_join.jsonl`, which git ignores, and it stores the answers in the table at the end. A stopped run continues with the same command. A run of more than 1,000 pairs (about $0.70 on 17 November 2026) stops before the first call. Give `--max-pairs` to allow more.

Until 17 November 2026, the answers were in four files in `data/`: `joins_v1.tsv`, `join_differents_v1.tsv`, `cannot_links_v1.tsv`, and `chain_sames_v1.tsv`. An LLM in a separate tool answered task files that the script wrote into a folder outside the repository. A one-time script copied the four files into the table, and the files were then removed. Their rows have the prompt version `job_folder`, and the column `imported_from` names the file. The git history holds the files and the script (commit `89c56ad`). `approach-a` and `compare` score a fixed distance limit and the LLM answers on labelled candidate pairs.

### Asking the join question through the API

The join question is in git: `prompts/join_v1.md`. Its rules are the same as the rules of the task files. Only the part about the answer format is new. The answer is JSON, not a file of JSON lines.

`scripts/subject_pair_ask.py` asks the question through the API. The join step and the chain step use it. Two models can answer. The LLM gets up to 25 pairs in one call and answers `same` or `different`, with the confidence `high` or `low`. The decision model gets one pair in one call and gives the probability of `same`. The code checks each answer. The LLM must give exactly one answer for each pair, in the order of the request. A failed check means that the request is asked again, up to `--tries` times. After that, the pair gets no answer.

`recheck` asks a model again about a sample of stored answers, and compares the new answer with the stored answer. It never changes a stored answer. It writes only into its run folder `runs/<name>/`, which git ignores:

```bash
source .venv/bin/activate && set -a && source .env && set +a
python3 scripts/subject_join.py recheck --run recheck_2026-11-17 --sample 50 --judge llm --dry-run   # draw the pairs, print the counts
python3 scripts/subject_join.py recheck --run recheck_2026-11-17 --judge llm                         # ask the LLM, print the comparison
python3 scripts/subject_join.py recheck --run recheck_2026-11-17 --judge decision                    # ask the decision model
python3 scripts/subject_join.py recheck --run recheck_2026-11-17 --judge llm --thinking low         # ask the LLM with a low thinking level
```

The first call draws the sample into `runs/<name>/pairs.tsv`: half `same` and half `different` answers. A stored row with the confidence `reused` is not drawn. Each later call asks the same pairs. The answers go to `answers_llm.jsonl` and `answers_decision.jsonl`. With `--thinking LEVEL`, the LLM uses that thinking level (`low`, `medium`, or `high`), and its answers go to `answers_llm-LEVEL.jsonl`. A stopped run continues with the same command.

`ask-chains` is the chain guard. The `same` answers can connect units in a chain: A joins B, and B joins C, but nobody compared A and C. `ask-chains` asks the LLM about each pair inside a chain of 3 or more units that no answer judged, with the prompt `prompts/chain_v2.md`. That prompt has the rules of `join_v1.md` and one line about the chain. The answers go into the same table with the question `chain`. A `different` answer stops the join in `subjects`. Run it after `ask`, with the same options:

```bash
python3 scripts/subject_join.py ask-chains --cache <units.pkl> --run 2026-12 --dry-run
python3 scripts/subject_join.py ask-chains --cache <units.pkl> --run 2026-12
```

### Labels

Each subject with 2 or more names gets a short label, the title of its page. Example: the names "Sugarcane farmers' dues (10); Sugarcane farmers' arrears (7)" get the label "Sugarcane farmers' arrears". `ask-labels` asks the LLM with the prompt `prompts/label_v2.md` for each subject of `results/subjects_v1.tsv` with no stored label for its exact set of names. One call holds up to 40 subjects. The code checks each label: one label for each subject, not empty, at most 150 characters, and no tab or line break. The prompt asks for 60 characters at most, but the official name of a law can be longer. The labels go into the table `subject_labels`. When one set of names has two or more labels, the newest label wins. `final` takes the stored label of each subject, or the name with the most speeches when no label exists.

```bash
python3 scripts/subject_join.py subjects --cache <units.pkl>
python3 scripts/subject_join.py ask-labels --run 2026-12 --dry-run
python3 scripts/subject_join.py ask-labels --run 2026-12
python3 scripts/subject_join.py final
python3 scripts/subject_join.py recheck-labels --run labels_check --sample 30 --seed 1   # old and new labels side by side
```

Until 17 November 2026, the labels were in `data/subject_labels_v1.tsv`, and an LLM in a separate tool wrote them from task files. A one-time script copied the file into the table, and the file was then removed. Those rows have the prompt version `job_folder`. The git history holds the file (commit `b21bd64`).

## Parent tags

The parent tag of a subject is the tag that means the same thing as the subject, or the tag that the subject is one part of. A tag that is only one part of the subject is not its parent. For example, the subject "Religious tourism development" does not have the parent `PRASAD Scheme`, because that scheme is one part of religious tourism.

A vote over the linked names cannot make this choice. In many subjects, one linked name out of 10 or more decides the vote, and its tag can be narrower than the subject or wrong. So a strict rule and the decision model choose the parent.

**The strict rule comes first, and it calls no model.** A linked tag is the tag that stage 5 gave to one name of the subject. When a subject has exactly one linked tag, and that tag is also nearer to the centre of the name vectors than each near tag, that tag is the parent. The column `decided_by` then holds `rule linked+nearest p1`. On 19 November 2026, the rule gave a parent to 7,162 of 21,888 subjects.

**The decision model decides each other subject:**

```bash
source .venv/bin/activate
set -a && source .env && set +a
python3 scripts/subject_parents.py --dry-run
python3 scripts/subject_parents.py --review
```

For each subject, the options are the tags of its linked names (at most 10, most speeches first), the 3 tags nearest to the centre of its name vectors, and NONE. The state holds the label, up to 10 names with their speech counts, and up to 3 examples from the speeches. A subject gets a parent only when one tag gets 0.7 or more. The answer goes into the table `subject_parents` by subject key, so a reload of the same subject keeps it. `scripts/load_subjects.py` takes the parent from that table. A subject is decided again when the question version changes, or when it has no parent and the tag list grew.

`--labels` decides only the named subjects. `--review` writes `results/parents_p1_<date>.tsv` with the vote parent next to the model's parent and its top options.

## Candidates for new tags

`scripts/new_tag_candidates.py` lists the subjects with no parent tag, 10 or more speeches, and 3 or more debates. It reads the parent from the table `subjects`, so the list follows the choice of the decision model. It writes `results/new_tag_candidates_v1.tsv` with the 5 nearest tags of each subject. It calls no model.

An LLM review batch classified each candidate as `new` (propose a new tag, with a name, type, and domain), `existing` (a tag that exists already fits), `general` (too general for a tag), or `other`. The working file for the manual review is `results/new_tag_proposals_v1.tsv`. Its last two columns, `current_subject_keys` and `current_parent`, link each row to the subjects of today by their stable keys. One row can cover two or more subjects, when a later step split the subject that the reviewers saw.

`data/new_tag_reviews_v1.tsv` holds the reviewer decisions in git: one row for each reviewed subject, keyed by the entity name IDs that the reviewers saw, with the review round. A rebuild of the subjects cannot make these answers again, so keep this file.


## Keeping answers when new speeches add names

The stored answers of the subject steps (joins, cannot-links, labels, tag reviews, and parents) are keyed by a set of entity name IDs. New speeches can add a name to a group, and then the set changes. `scripts/subject_carry.py` copies the answers of a group to its new set of names, when the group only gained close names:

- The new group holds every name of exactly one old group, and each added name was in no old group.
- Each added name has a cosine distance of 0.10 or less to the centre of the old group. The centre is the normalised mean of the vectors of the old names. On 2026-11-06, 95% of the names in the old groups were at 0.10 or less from the centre of the other names of their group.
- The group grows by 50% or less.

A group that fails a check goes to the join, label, and parent steps again. A subject keeps its answers when each of its groups keeps them, and the subject grows by 50% or less.

The old groups come from the table `subject_units` (`db/init/14-subject-units.sql`). `scripts/load_subjects.py` saves the groups of each subject there, in the same transaction that loads the subjects. So the record of the old groups always matches the subjects in use, and no file is needed. The table only takes new rows. The newest set is the set in use. The centres of the old groups come from the name vectors in `entity_names`.

```bash
python3 scripts/subject_join.py candidates --cache <new.pkl>     # after the new names are linked
python3 scripts/subject_carry.py sort --new <new.pkl>            # counts and a sample to read
python3 scripts/subject_carry.py sort --new <new.pkl> --apply    # copy the answers
```

`--apply` adds copies and deletes nothing. It saves a backup of each data file first.
