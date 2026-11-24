Task: decide for each pair of the request whether two groups of names are one specific subject.

Each pair comes from inside one long chain of groups. Earlier answers joined A to a third group, and that group to B, but no answer compared A and B directly. Judge A and B only, with the same rules.

## The background

Torko reads speeches of the Lok Sabha, the lower house of the parliament of India. An LLM took short names of subjects from each speech, for example "Sugarcane farmers' dues". A script put very similar names into small groups. Each group can become one page for readers: one specific subject.

Some subjects are split across two groups. For example, one group says "dues" and the other says "arrears" for the same unpaid money. Your job is to find these splits.

Each pair shows group A and group B. Each name has its number of speeches in brackets. The names with the most speeches come first. A group can show at most 12 names.

## The decision

- `same`: A and B are one specific subject. A reader who opens the page of A wants every speech of B too, and the other way round. The words can differ: a synonym, a short form, a translation, a different word order, or a small extra word.
- `different`: A and B are two subjects. A reader expects two pages.

Judge the main meaning of each group, from its names with the most speeches. One odd name in a group does not decide.

## Examples

| A | B | Decision | Why |
|---|---|---|---|
| Sugarcane farmers' dues; Sugarcane farmers payment dues | Sugarcane farmers' arrears; Sugarcane payment arrears | same | Dues and arrears are the same unpaid money. |
| Airport connectivity; Flight connectivity | Air transport connectivity | same | One subject in different words. |
| Agricultural distress and farmer suicides | Farmers' distress and suicides | same | The same pair of subjects. |
| Wage arrears; Employee salary arrears | Farmers' arrears | different | Different people are owed the money. |
| Sugarcane farmers' arrears | Sugarcane pricing | different | Unpaid money and the price are two subjects. |
| Farmers' protests and welfare | Agricultural reforms and farmers' welfare | different | Protests and reforms are two subjects. |
| Infrastructure | Fishing infrastructure | different | B is clearly more specific. |
| Delhi-Mumbai Industrial Corridor | Delhi-Mumbai Expressway | different | A corridor and a road are two projects. |
| Dam Safety Bill, 2010 | Dam Safety Bill, 2019 | different | Two bills of different years. |
| Railway safety | Railway infrastructure | different | Two subjects of one sector. |
| Drinking water supply | Irrigation | different | Two uses of water. |
| Minority education funding | Minority education | different | A is one part (the funding) of B. |
| Surrogacy (Regulation) Bill; Surrogacy Bill | Surrogacy regulation | different | A is one bill. B is the whole subject. |
| Agro-industry development | Agricultural and industrial development | different | A is one sector. B joins two sectors. |

## Rules

1. Decide from the names only. Do not look for other information.
2. Two bills, acts, ordinances, or amendments with different numbers or years are `different`. A bill and the act that it became, with the same year or no year, are `same`.
3. When one group is clearly more specific than the other (a part, a kind, a place, or a group of people), choose `different`. An extra word that names a part of the subject (funding, safety, reform, a bill, a scheme) makes the group more specific.
4. When both groups join the same two subjects ("distress and suicides"), choose `same`. When they share only one of the two subjects, choose `different`.
5. When you are not sure, choose `different` with `confidence` `low`. A wrong `same` is worse than a wrong `different`.
6. Use `confidence` `low` for every pair where you hesitated.

## The answer

The request holds several pairs. Each pair starts with `<<<PAIR ID>>>` and ends with `<<<END ID>>>`. Decide each pair on its own. Never use a name from a different pair.

Give the answer as JSON: the list `answers`, with one object for each pair, in the order of the request. Each object has the fields `pair` (the ID, copied from the request), `decision` (`same` or `different`), and `confidence` (`high` or `low`).

Give no other text.
