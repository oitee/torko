# Seed tag list, version 1

This folder holds the first tag list of Torko. Torko reads the debate transcripts of the Lok Sabha, the lower house of the Parliament of India. A tag is a label that a speech can carry, for example "Farmers".

The file `data/tags/seed_tags_v1.tsv` is the tag list. It came from the keywords that sansad.in gives to each debate. An LLM sorted the keywords and joined the keywords that mean the same thing. The script `src/torko/enrich/tags/build_seed_tags.py` did that work, with the two prompts in `prompts/seed_tags/`. The input files and the LLM answers of that first run are not kept. The git history holds them.

## How to make a new list

The script can make a new list from the database. It reads the keywords, asks the LLM, and checks each answer. Each run has a name and its own folder, `var/runs/seed_tags/<name>/`. Git ignores that folder. A run never changes `data/tags/seed_tags_v1.tsv`.

```bash
source .venv/bin/activate && set -a && source .env && set +a
python -m torko.enrich.tags.build_seed_tags keywords --run 2026-11            # database -> tags_raw.tsv, no model
python -m torko.enrich.tags.build_seed_tags classify --run 2026-11 --dry-run  # the counts, no model
python -m torko.enrich.tags.build_seed_tags classify --run 2026-11            # LLM: type, domain, description
python -m torko.enrich.tags.build_seed_tags merge --run 2026-11               # LLM: join the keywords with the same meaning
python -m torko.enrich.tags.build_seed_tags build --run 2026-11               # no model: seed_tags.tsv and the checks
```

- `keywords` takes each keyword that 2 or more debates carry.
- `keywords --sample 40` keeps only the 40 most frequent keywords, for a small test.
- `classify` and `merge` skip each file that has an answer. So a stopped run continues with the same command.
- The script asks again when an answer fails a check, up to 3 times. Examples of a failed check: a keyword is missing, a keyword is in two groups, or a domain is not in the list of the prompt.
- The script computes each debate count. It does not take a count from the LLM.
- `build` checks that each keyword is in exactly one tag and that the debate counts balance.

The new list is `var/runs/seed_tags/<name>/seed_tags.tsv`. To use it, a person must compare it with the list in use and replace `data/tags/seed_tags_v1.tsv`. That step changes the tags of the site, so no script does it.

Each tag has a type, a domain, a one-line description, and aliases. An alias is another spelling or another name for the same tag. Types without a ministry (place, group, role, person) have the domain `-`.

The script `src/torko/enrich/tags/load_tags.py` loads this file into the database table `tags`. It calls no model.

| File | Content |
|---|---|
| `data/tags/seed_tags_v1.tsv` | The tag list. |
| `prompts/seed_tags/classify_v1.md` | The prompt that gives each keyword a type and a domain. |
| `prompts/seed_tags/merge_v1.md` | The prompt that joins the keywords with the same meaning. |
