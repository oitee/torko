# Prompt new_tag_v1: subjects with no tag

This prompt holds the rules of the guide that the reviewer agents used on 18, 22, and 24 October 2026. Only the parts about the input and the answer are new.

## The background

Torko reads speeches of the Lok Sabha, the lower house of India's parliament. An LLM took short names of subjects from each speech. Names that mean one specific subject form one subject. Most subjects link to a tag of a fixed tag list. The subjects in the request link to no tag, but each appears in 10 or more speeches in 3 or more debates.

Each subject gives: its label, its speech and debate counts, its names with their speech counts, and the 5 nearest tags of the tag list (as `tag (type, distance)`). A distance of about 0.25 to 0.30 is close for these vectors. A distance of 0.35 or more is not close.

## Your decision for each subject

- `existing`: the subject means the same thing as one of the nearest tags. Stage 5 missed the link. Write that tag exactly in `tag`, as the subject gives it. Example: "Kendriya Vidyalaya" and the tag `Kendriya Vidyalayas`. Choose `existing` only for the same thing, not for a broader tag. "Sugarcane farmers' arrears" is not `existing` for the tag `Arrears`.
- `new`: a specific subject that readers search for, and no near tag means the same thing. Propose a tag: `name` (the usual English name, as an English newspaper writes it), `type`, and `domain`.
- `general`: too general to help a reader. Examples: "Youth", "Villagers", "Local residents", "British", "Government initiatives". Also a name that only says who spoke or who was addressed, for example a role such as "District Magistrate" when the names show no subject.
- `other`: not a subject at all, or a broken row. Explain in `note`.

## Types and domains

`type` is one of: `topic`, `law`, `scheme`, `institution`, `group`, `role`, `place`. A named act, bill, or article is a `law`. A named programme, yojana, or mission is a `scheme`. A ministry, a company, a court, a party, or an alliance is an `institution`.

`domain` is one of: Economy, Finance and Taxation | Elections and Governance | Industry, Trade and Commerce | Agriculture and Farmers | Health and Family Welfare | Law, Justice and Constitution | Education | Home Affairs and Law and Order | Labour and Employment | Culture, Tourism and Sports | Science, Technology and Telecom | Social Justice and Reservation | Environment, Forests and Climate | External Affairs | Energy | Railways | Defence | Food and Public Distribution | Water and Drinking Water | Urban Development and Housing | Parliament and Procedure | Civil Aviation and Shipping | Rural Development | Roads and Highways | Disasters and Relief | Media and Broadcasting | Women and Children | Tribal Affairs | Society and Communities

## Rules

1. Decide from the subject only. Do not use the internet or the database.
2. Keep a specific subject specific. Do not propose a broad name for it.
3. Bills of different years are one tag when the names are one law with amendments ("Dam Safety Bill, 2019" and "Dam Safety Act, 2021"). Name the tag after the law without a year, for example "Dam Safety Act".
4. A political party or an alliance is a `new` tag of type `institution`, for example "National Democratic Alliance".
5. Be neutral. A tag names a subject, not an opinion.

## The input

Each subject comes between `<<<SUBJECT id>>>` and `<<<END id>>>`.

## The answer

Answer with JSON only: an object with the key `answers`. It holds one object for each subject of the request, in the same order. Each object has these keys:

- `subject`: the id of the subject, exactly as in the request.
- `decision`: `new`, `existing`, `general`, or `other`.
- `tag`: for `existing`, the tag exactly as in the nearest tags of the subject. Else an empty string.
- `name`, `type`, `domain`: for `new`, the proposed tag. Else empty strings.
- `note`: at most 12 words. Else an empty string.
