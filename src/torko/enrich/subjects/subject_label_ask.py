"""Ask the LLM for a short label of each subject: the title of the subject page. src/torko/enrich/subjects/subject_join.py uses it.

A request holds up to BATCH_SUBJECTS subjects. Each subject shows its names with their speech counts. The code checks
each answer: one label for each subject of the request, in the same order, not empty, at most MAX_LABEL characters,
and no tab or line break. A failed check means that the request is asked again. After `tries` calls, the subjects of
that request get no label.
"""
from __future__ import annotations

import re
from pathlib import Path

from torko.enrich.subjects.subject_pair_ask import DEFAULT_LLM, PROMPTS, batches, llm_batches, read_done

LABEL_PROMPT = "label_v2.md"
BATCH_SUBJECTS = 40
SHOW_NAMES = 15
MAX_LABEL = 150  # the prompt asks for 60 characters, but an official law name can be longer (128 is known). Longer: asked again.
LABEL_SCHEMA = {"type": "object", "required": ["labels"], "properties": {"labels": {"type": "array", "items": {
    "type": "object", "required": ["subject", "label"],
    "properties": {"subject": {"type": "string"}, "label": {"type": "string"}}}}}}


def subject_block(sid: str, names: str) -> str:
    return f"<<<SUBJECT {sid}>>>\nNames: {names}\n<<<END {sid}>>>\n"


def clean_label(label: str) -> str:
    return re.sub(r" +", " ", label).strip()


def check_labels(answers: list[dict], ids: list[str]) -> tuple[list[dict], list[str]]:
    """The label rows of one request, and the problems. A problem means that the request is asked again."""
    problems = []
    got = [a.get("subject") for a in answers]
    if got != ids:
        missing = [i for i in ids if i not in got]
        extra = [i for i in got if i not in ids]
        problems.append(f"the subjects are not the subjects of the request in the same order: {len(got)} labels for "
                        f"{len(ids)} subjects, missing {missing[:3]!r}, not in the request {extra[:3]!r}")
    rows = []
    for a in answers:
        raw = str(a.get("label", ""))
        label = clean_label(raw)
        if not label:
            problems.append(f"an empty label for {a.get('subject')!r}")
        elif len(label) > MAX_LABEL:
            problems.append(f"a label of {len(label)} characters for {a.get('subject')!r}: {label[:40]!r}")
        if re.search(r"[\t\r\n]", raw):
            problems.append(f"a tab or a line break in the label of {a.get('subject')!r}")
        rows.append({"subject": a.get("subject"), "label": label})
    return rows, problems


def ask_labels(subjects: list[tuple[str, str, str]], out: Path, model: str = DEFAULT_LLM, workers: int = 4,
               tries: int = 3, thinking: str | None = None) -> int:
    """Ask a label for each subject (subject ID, name line, subject key) that has no line in `out` for the same key.
    Append each checked label, with its subject key, to `out`. Print the model and the token counts.
    Return the count of subjects with no label."""
    done = read_done(out, "subject")
    todo = [s for s in subjects if done.get(s[0], {}).get("subject_key") != s[2]]
    key_of = {s[0]: s[2] for s in todo}

    def check(answers, batch):
        rows, problems = check_labels(answers, [s[0] for s in batch])
        return [dict(r, subject_key=key_of.get(r["subject"])) for r in rows], problems

    prompt_text = (PROMPTS / LABEL_PROMPT).read_text(encoding="utf-8")
    failed_batches, tokens = llm_batches(
        batches(todo, BATCH_SUBJECTS), out, model, prompt_text, LABEL_SCHEMA, "labels",
        lambda batch: "\n".join(subject_block(*s) for s in batch),
        check,
        {"model": model, "prompt": LABEL_PROMPT.rsplit(".", 1)[0]}, workers, tries, thinking)
    failed = [(s[0], problems) for batch, problems in failed_batches for s in batch]
    for sid, problems in failed[:10]:
        print(f"  {sid}: NO LABEL after {tries} tries. {'; '.join(problems[:2])}", flush=True)
    print(f"llm {model}{f' thinking {thinking}' if thinking else ''}: {len(todo) - len(failed)} of {len(todo)} "
          f"subjects labelled, {len(done)} labelled before. Tokens: input {tokens['input']:,}, output "
          f"{tokens['output']:,}, thinking {tokens['thinking']:,}.", flush=True)
    return len(failed)
