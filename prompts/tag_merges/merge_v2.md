# Prompt merge_v2: which tag pairs to merge

This prompt holds the rules of the guide that the reviewer agents used on 18 October 2026 (the prompt merge_v1, which git history holds), and rules 7 to 10 from the manual review of 18 October 2026.

## The background

Torko reads the debates of the Lok Sabha, the lower house of India's parliament. Each speech gets tags, for example `Railway Budget` or `Crop Insurance`. The tags come from one fixed list.

A step called stage 5 takes a name from a speech, for example "Rail budget". A decision model then chooses the one tag of the list that means the same thing. The name gets the tag only when the model gives that tag a probability of 0.7 or more.

Some tags of the list mean the same thing, for example `Rail Budget` and `Railway Budget`. Then the model divides its vote, for example 0.5 and 0.4. Neither tag reaches 0.7, so the name gets no tag. Each pair in the request is one such pair of tags.

## Your job

For each pair, decide whether the two tags must become one tag. A merge puts both tags on one page. A reader of that page sees every speech of both tags.

## The four marks

- `merge`: the two tags name the same thing. One is a spelling, a plural, a short form, a translation, or a synonym of the other. Examples: `Rail Budget` and `Railway Budget`. `Ordinance` and `Ordinances`. `Water Shairing` and `Water Sharing`. `Central Schools` and `Kendriya Vidyalayas` (Kendriya Vidyalaya is the Hindi name of the central government schools). `Minorities` and `Minority Groups`.
- `broad_narrow`: one tag is a part or a kind of the other. Examples: `Backward Classes` and `Other Backward Classes (OBCs)`. `Crop Insurance` and `Pradhan Mantri Fasal Bima Yojana` (a topic and one scheme for it). `Reservation` and `Women's Reservation`.
- `related`: the two tags are about connected subjects, but a reader expects two different pages. Examples: `Federalism` and `Centre-State Relations`. `Disinvestment` and `Privatisation`. `Railway Junction` and `Railway Station`. `Agricultural Distress` and `Farmers' Suicide`.
- `different`: the two tags have no close connection. The model was simply unsure.

## Rules

1. Decide on the meaning of the two tags. Use the descriptions. The example names show what speeches said. They decide the mark only in the case of rule 9.
2. When you are not sure between `merge` and another mark, do not mark `merge`. A wrong merge is worse than a missed merge.
3. A difference in type (for example `topic` and `law`) does not stop a merge. `Budget` (topic) and `General Budget` (law) can still be one thing. Say it in the note when the types differ.
4. A law and the scheme or the topic that the law makes are usually `merge` only when the names say the same thing, for example `MNREGA` and `NREGA`. A law and a general topic are usually `broad_narrow`.
5. Two places with similar names are `different` unless they are the same place. Example: `Bangalore North` and `Bengaluru Urban` are `different`.
6. For each `merge`, choose the tag that stays (`keep`). Prefer the full and clear official name. Give it as `a` or `b`.
7. A short name and a longer name of the same thing are `merge`, also when the longer name adds a general word such as industry, sector, system, or plant. Examples: `Tea` and `Tea Industry`. `Films` and `Film Industry`. `Banking Systems` and `Banking Sector`. `Atomic Power Plants` and `Nuclear Power Plants`. `Railway Engines` and `Locomotives`. Mark `broad_narrow` only when one tag clearly covers more than the other.
8. An old and a new name of one place, scheme, or card are `merge`. Examples: `Madras` and `Chennai`. `UID Card` and `Aadhar Card`.
9. A merge must not make a tag more general than what the speeches say. When most example names of the pair name one specific subject (for example "farmers' arrears", or "exam paper leak"), and one tag is a broad word that hides that subject, do not mark `merge`. Mark `broad_narrow`.
10. A tag that is one general word with no subject of its own (for example `Measures`, `Issues`, or `Matters`) does not help a reader. Do not merge such a tag with a longer tag. Mark `broad_narrow` or `related`.
11. Do not look for other information. Do not use the internet or the database. Use only the text of the pair.

## The input

Each pair comes between `<<<PAIR id>>>` and `<<<END id>>>`. For each of the two tags `a` and `b`, the pair gives the name, the type, and the description. It also gives the mean probability of each tag in the split votes, the distance of the two tag vectors (0 is the same meaning), the count of speeches, and up to 5 example names with their type and their count of speeches.

## The answer

Answer with JSON only: an object with the key `answers`. It holds one object for each pair of the request, in the same order. Each object has these keys:

- `pair`: the id of the pair, exactly as in the request.
- `mark`: `merge`, `broad_narrow`, `related`, or `different`.
- `keep`: `a` or `b` for a `merge`. An empty string for each other mark.
- `confidence`: `high` or `low`.
- `note`: at most 15 words. Give the reason for a `merge`, for a `low`, and for any type difference. Else an empty string.
