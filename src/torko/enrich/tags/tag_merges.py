"""Resolve the accepted merges of near-duplicate tags into one kept tag for each group.

A merge row says that tag_from means the same thing as tag_into. Rows can join into chains or loops,
for example A -> B -> C. All tags that the rows join form one group, and the whole group goes into one kept tag.
A group with exactly one tag that is never a tag_from keeps that tag. Any other group needs a target row,
which names its kept tag. A target row can also give the kept tag a new name.

A person chooses the kept tag of such a group. No count chooses it. The tag with the most debates is often an old
name: "Bombay" can have more debates than "Mumbai", but "Mumbai" is the correct name today.

The rows come from the table pipeline.tag_merge_decisions, which holds each decision of a manual review. The table
only takes new rows. For each pair, the newest row of `merge` or `no` wins. For each kept tag, the newest `target`
row wins.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import text

DECISIONS = ("merge", "no", "target")
DECISION_FIELDS = ("decision", "tag_from", "tag_into", "new_name", "new_type")


@dataclass
class Group:
    target: str
    members: list[str]                      # the merged tags, without the target
    new_name: str | None = None
    new_type: str | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def final_name(self) -> str:
        return self.new_name or self.target


def resolve(merges: list[dict], targets: list[dict]) -> list[Group]:
    """merges: rows with tag_from, tag_into, new_name, new_type. targets: rows with target and new_name.
    Raises ValueError when a group has no clear target, or when a rename or type change conflicts."""
    parent: dict[str, str] = {}

    def find(x: str) -> str:
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for r in merges:
        parent[find(r["tag_from"])] = find(r["tag_into"])
    groups: dict[str, set[str]] = {}
    for r in merges:
        groups.setdefault(find(r["tag_from"]), set()).update((r["tag_from"], r["tag_into"]))
    sources = {r["tag_from"] for r in merges}
    chosen = {t["target"]: t for t in targets}
    used_targets: set[str] = set()
    out = []
    for tags in groups.values():
        named = sorted(tags & set(chosen))
        if len(named) > 1:
            raise ValueError(f"the group {sorted(tags)} has two target rows: {named}")
        if named:
            target = named[0]
            used_targets.add(target)
        else:
            sinks = sorted(tags - sources)
            if len(sinks) != 1:
                raise ValueError(f"the group {sorted(tags)} needs a target row in pipeline.tag_merge_decisions")
            target = sinks[0]
        rows = [r for r in merges if r["tag_from"] in tags]
        names = {r["new_name"] for r in rows if r.get("new_name")} - {target}
        if named and chosen[target].get("new_name"):
            names = {chosen[target]["new_name"]}
        types = {r["new_type"] for r in rows if r.get("new_type")}
        if len(names) > 1 or len(types) > 1:
            raise ValueError(f"the group {sorted(tags)} has conflicting new names {names} or types {types}")
        out.append(Group(target=target, members=sorted(tags - {target}),
                         new_name=next(iter(names), None), new_type=next(iter(types), None),
                         notes=[r["note"] for r in rows if r.get("note")]))
    unused = sorted(set(chosen) - used_targets)
    if unused:
        raise ValueError(f"target rows name tags that are in no group: {unused}")
    return sorted(out, key=lambda g: g.final_name.casefold())


def decision_key(row: dict) -> tuple:
    """The thing that a decision row decides: an unordered pair for `merge` and `no`, the kept tag for `target`."""
    if row["decision"] == "target":
        return ("target", row["tag_into"])
    return ("pair", *sorted((row["tag_from"], row["tag_into"])))


def check_decision(row: dict, tags: set[str] | None = None) -> list[str]:
    """The problems of one decision row. tags: the tag names that exist, or None for no check of the names.
    The same rules as the CHECK statements of the table, with a clear message."""
    problems = []
    d, a, b = row.get("decision"), row.get("tag_from"), row.get("tag_into")
    if d not in DECISIONS:
        return [f"unknown decision {d!r}"]
    if not b:
        problems.append("tag_into is empty")
    if (d == "target") != (not a):
        problems.append("a target row has no tag_from, and each other row has one")
    if a and a == b:
        problems.append("tag_from and tag_into are the same tag")
    if d == "no" and (row.get("new_name") or row.get("new_type")):
        problems.append("a `no` row has no new name and no new type")
    if d == "target" and row.get("new_type"):
        problems.append("a target row has no new type")
    for t in (a, b):
        if tags is not None and t and t not in tags:
            problems.append(f"tag {t!r} is not in the table tags")
    return problems


def current_decisions(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """rows: all decision rows, oldest first. Returns (merge rows, target rows) of the newest decision of each pair
    and each kept tag, in the form that resolve() reads. A pair whose newest decision is `no` gives no merge row."""
    newest: dict[tuple, dict] = {}
    for r in rows:
        newest[decision_key(r)] = r
    merges = [{"tag_from": r["tag_from"], "tag_into": r["tag_into"], "new_name": r.get("new_name") or "",
               "new_type": r.get("new_type") or "", "note": r.get("reason") or ""}
              for r in newest.values() if r["decision"] == "merge"]
    targets = [{"target": r["tag_into"], "new_name": r.get("new_name") or "", "note": r.get("reason") or ""}
               for r in newest.values() if r["decision"] == "target"]
    return merges, targets


def read_decisions(conn) -> list[dict]:
    return [dict(r._mapping) for r in conn.execute(text(
        f"SELECT {', '.join(DECISION_FIELDS)}, reason FROM pipeline.tag_merge_decisions ORDER BY id"))]


def add_decisions(conn, rows: list[dict], imported_from: str | None = None) -> int:
    """Store each row whose decision differs from the newest stored decision of its pair or kept tag.
    Returns the count of new rows."""
    newest = {decision_key(r): r for r in read_decisions(conn)}
    new = []
    for r in rows:
        if r["decision"] == "no":
            a, b = sorted((r["tag_from"], r["tag_into"]))
            r = {**r, "tag_from": a, "tag_into": b}
        old = newest.get(decision_key(r))
        if old is not None and all((old.get(f) or None) == (r.get(f) or None) for f in (*DECISION_FIELDS, "reason")):
            continue
        new.append(r)
        newest[decision_key(r)] = r
    if new:
        conn.execute(text("""
            INSERT INTO pipeline.tag_merge_decisions (decision, tag_from, tag_into, new_name, new_type, reason,
                                                      imported_from)
            VALUES (:decision, :tag_from, :tag_into, :new_name, :new_type, :reason, :imported_from)"""),
            [{f: (r.get(f) or None) for f in (*DECISION_FIELDS, "reason")} | {"imported_from": imported_from}
             for r in new])
    return len(new)


def load_groups(conn) -> list[Group]:
    """The groups of the decisions in use."""
    return resolve(*current_decisions(read_decisions(conn)))


def merged_aliases(target_aliases: list[str], target_name: str, final_name: str,
                   members: list[tuple[str, list[str]]], norm) -> list[str]:
    """The aliases of the kept tag after the merge: its own aliases, its old name when it is renamed, and the name
    and aliases of each merged tag. norm: the name normaliser of the link step. A duplicate after norm is dropped,
    and so is any alias equal to the final name."""
    out, seen = [], {norm(final_name)}
    extra = [target_name] if target_name != final_name else []
    for a in [*target_aliases, *extra, *(x for name, aliases in members for x in (name, *aliases))]:
        n = norm(a)
        if n and n not in seen:
            seen.add(n)
            out.append(a)
    return out
