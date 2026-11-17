"""Ask a model whether two groups of names are one specific subject. The join step and the chain step use this module.

Two kinds of model can answer:
  llm       the generative LLM (llm.py). One call holds up to BATCH_PAIRS pairs. Each answer is `same` or `different`,
            with the confidence `high` or `low`.
  decision  the decision model (decision_model.py). One call holds one pair. The answer is the probability of `same`.

Each checked answer goes as one JSON line into an answer file. A pair with a line in that file is not asked again, so a
stopped run continues with the same command. A pair whose answer fails the checks after `tries` calls gets no line.
"""
from __future__ import annotations

import json
import re
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

PROMPTS = REPO / "tags" / "subject_groups" / "prompts"
JOIN_PROMPT = "join_v1.md"
DEFAULT_LLM = "gemini-3.8-flash"
JUDGES = ("llm", "decision")
DECISIONS = ("same", "different")
CONFIDENCES = ("high", "low")
BATCH_PAIRS = 25
SAME_P = 0.5   # the decision model: `same` when the probability of `same` is at least this value
ANSWER_SCHEMA = {"type": "object", "required": ["answers"], "properties": {"answers": {"type": "array", "items": {
    "type": "object", "required": ["pair", "decision", "confidence"],
    "properties": {"pair": {"type": "string"}, "decision": {"type": "string", "enum": list(DECISIONS)},
                   "confidence": {"type": "string", "enum": list(CONFIDENCES)}}}}}}


def pair_block(pid: str, a: str, b: str) -> str:
    """The text of one pair in a request. a and b are the name lines of the two groups (subject_join.unit_line)."""
    return f"<<<PAIR {pid}>>>\nA: {a}\nB: {b}\n<<<END {pid}>>>\n"


def batches(items: list, size: int) -> list[list]:
    return [items[i:i + size] for i in range(0, len(items), size)]


def check_llm_answers(answers: list[dict], ids: list[str]) -> tuple[list[dict], list[str]]:
    """The answer rows of one request, and the problems. A problem means that the request is asked again.
    The request must get exactly one answer for each pair, in the order of the request."""
    problems = []
    got = [a.get("pair") for a in answers]
    if got != ids:
        missing = [i for i in ids if i not in got]
        extra = [i for i in got if i not in ids]
        problems.append(f"the pairs are not the pairs of the request in the same order: {len(got)} answers for "
                        f"{len(ids)} pairs, missing {missing[:3]!r}, not in the request {extra[:3]!r}")
    for a in answers:
        if a.get("decision") not in DECISIONS:
            problems.append(f"unknown decision {a.get('decision')!r} for {a.get('pair')!r}")
        if a.get("confidence") not in CONFIDENCES:
            problems.append(f"unknown confidence {a.get('confidence')!r} for {a.get('pair')!r}")
    rows = [{"pair": a["pair"], "decision": a["decision"], "confidence": a["confidence"]} for a in answers]
    return rows, problems


def rules_text(prompt: str) -> str:
    """The background, the examples, and the rules of a prompt file: the part from `## The background` up to the
    part `## The answer`. The decision model gets this part as the instructions of its question."""
    m = re.search(r"^## The background.*?(?=^## The answer)", prompt, flags=re.S | re.M)
    if not m:
        raise ValueError("the prompt has no part `## The background` before a part `## The answer`")
    return m.group(0).strip()


def decision_question(rules: str) -> dict:
    from decision_model import choice_q
    return choice_q("Are group A and group B one specific subject? Decide with the rules below.\n\n" + rules, {
        "same": "A and B are one specific subject. A reader who opens the page of A wants every speech of B too.",
        "different": "A and B are two subjects. A reader expects two pages."})


def check_decision_answer(pid: str, probs: dict[str, float]) -> tuple[dict, list[str]]:
    """The answer row of one pair from the probabilities of the decision model, and the problems."""
    from decision_model import sum_is_off
    problems = []
    if sum_is_off(list(probs.values())):
        problems.append(f"the probabilities do not add up to 1: {probs!r}")
    p_same = round(float(probs.get("same", 0.0)), 4)
    return {"pair": pid, "decision": "same" if p_same >= SAME_P else "different", "p_same": p_same}, problems


def read_done(path: Path, key: str = "pair") -> dict[str, dict]:
    """The answer lines of an answer file: item ID (the field `key`) -> row. A missing file gives an empty dict."""
    if not path.exists():
        return {}
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return {r[key]: r for r in rows}


def llm_batches(batches_: list[list], out: Path, model: str, prompt_text: str, schema: dict, list_key: str,
                body_of, check, extra: dict, workers: int = 4, tries: int = 3,
                thinking: str | None = None) -> tuple[list, dict]:
    """Ask the LLM once for each batch, check the answer, and append each good answer row to `out` as a JSON line.
    body_of(batch) -> request text. check(answer list, batch) -> (rows, problems). A batch whose answer fails the
    checks after `tries` calls writes nothing. Returns ([(batch, problems)] of the failed batches, token counts)."""
    from llm import ApiError, api_key, generate
    key = api_key()
    out.parent.mkdir(parents=True, exist_ok=True)
    lock = threading.Lock()
    tokens = {"input": 0, "output": 0, "thinking": 0}
    if thinking:
        extra = dict(extra, thinking=thinking)

    def one(batch):
        problems = []
        for _ in range(tries):
            try:
                answer, used = generate(model, prompt_text, body_of(batch), key, schema, thinking=thinking)
            except (ApiError, ValueError) as e:
                problems = [str(e)]
                continue
            with lock:
                for k in tokens:
                    tokens[k] += used.get(k) or 0
            rows, problems = check(answer.get(list_key, []), batch)
            if not problems:
                with lock, out.open("a", encoding="utf-8") as f:
                    for r in rows:
                        f.write(json.dumps(dict(r, **extra), ensure_ascii=False) + "\n")
                return None
        return batch, problems

    with ThreadPoolExecutor(max_workers=workers) as pool:
        failed = [r for r in pool.map(one, batches_) if r is not None]
    return failed, tokens


def ask_pairs(pairs: list[tuple[str, str, str]], out: Path, judge: str, model: str, prompt: str = JOIN_PROMPT,
              workers: int = 4, tries: int = 3, thinking: str | None = None) -> int:
    """Ask each pair (pair ID, name line A, name line B) that has no line in `out`. Append each checked answer to `out`.
    Print the model and the token counts. Return the count of pairs with no good answer.
    thinking: the thinking level of the LLM (llm.THINKING_LEVELS), or None for the default of the model."""
    done = read_done(out)
    todo = [p for p in pairs if p[0] not in done]
    prompt_text = (PROMPTS / prompt).read_text(encoding="utf-8")
    prompt_version = prompt.rsplit(".", 1)[0]
    out.parent.mkdir(parents=True, exist_ok=True)
    lock = threading.Lock()
    tokens = {"input": 0, "output": 0, "thinking": 0}

    def write(rows: list[dict]) -> None:
        with lock, out.open("a", encoding="utf-8") as f:
            for r in rows:
                extra = {"thinking": thinking} if thinking else {}
                f.write(json.dumps(dict(r, judge=judge, model=model, prompt=prompt_version, **extra)) + "\n")

    if judge == "llm":
        failed_batches, tokens = llm_batches(
            batches(todo, BATCH_PAIRS), out, model, prompt_text, ANSWER_SCHEMA, "answers",
            lambda batch: "\n".join(pair_block(*p) for p in batch),
            lambda answers, batch: check_llm_answers(answers, [p[0] for p in batch]),
            {"judge": judge, "model": model, "prompt": prompt_version}, workers, tries, thinking)
        failed = [(p[0], problems) for batch, problems in failed_batches for p in batch]
    elif judge == "decision":
        failed = []
        if thinking:
            raise ValueError("the decision model has no thinking level")
        from decision_model import DecisionError, api_key, choice_probabilities, decide
        key = api_key()
        question = decision_question(rules_text(prompt_text))

        def one(p):
            pid, a, b = p
            problems = []
            for _ in range(tries):
                try:
                    data = decide(f"Group A: {a}\nGroup B: {b}", {"join": question}, key, model)
                    probs = choice_probabilities(data["answers"]["join"], list(DECISIONS))
                except DecisionError as e:
                    problems = [str(e)]
                    continue
                row, problems = check_decision_answer(pid, probs)
                if not problems:
                    write([row])
                    return []
            return [(pid, problems)]
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for result in pool.map(one, todo):
                failed += result
    else:
        raise ValueError(f"unknown judge {judge!r}")

    for pid, problems in failed[:10]:
        print(f"  {pid}: NO ANSWER after {tries} tries. {'; '.join(problems[:2])}", flush=True)
    line = f"{judge} {model}{f' thinking {thinking}' if thinking else ''}: {len(todo) - len(failed)} of {len(todo)} pairs answered, {len(done)} answered before"
    if judge == "llm":
        line += f". Tokens: input {tokens['input']:,}, output {tokens['output']:,}, thinking {tokens['thinking']:,}"
    print(line + ".", flush=True)
    return len(failed)
