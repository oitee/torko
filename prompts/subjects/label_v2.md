Task: write one clean label for each subject of the request.

## The background

Torko reads speeches of the Lok Sabha, the lower house of the parliament of India. An LLM took short names of subjects from each speech. A script put names that mean one specific subject into one group. Each group becomes one page for readers. The label is the title of that page.

Each subject shows its names. Each name has its number of speeches in brackets. The names with the most speeches come first.

## A good label

- Names the one specific subject that all the main names share. Look at the names with the most speeches first.
- Is short: 2 to 6 words. At most 60 characters. The official name of a law, scheme, or institution can be longer than 60 characters: keep it in full. Do not shorten it to a short form that readers do not know.
- Uses plain English, as an English newspaper writes it. Translate a Hindi name. Spell out a short form when the full form is common, for example "Mahatma Gandhi National Rural Employment Guarantee Act" for MGNREGA. Keep a short form that readers know better than the long form, for example "GST" or "AIIMS", inside the label: "GST compensation to states".
- Uses sentence case: a capital letter only at the start and for proper names. Example: "Sugarcane farmers' arrears", not "Sugarcane Farmers' Arrears".
- Keeps the official name of a named law, scheme, institution, or programme. Example: "Ayushman Bharat Pradhan Mantri Jan Arogya Yojana" or the shorter official form "Ayushman Bharat".
- Keeps a year or a number only when all the main names have the same year or number.
- Is neutral. It names the subject, not a side or an opinion. Write "Farm laws", not "Black farm laws" or "Historic farm reforms". Write "Price rise", not "Unbearable price rise".

## A bad label

- Too broad: "Agriculture" for names about crop insurance claims. Too narrow: one place or one year when the names cover many.
- Joins two subjects with "and" when the main names are about one subject. Use "and" only when most main names join the same two subjects, for example "Agricultural distress and farmer suicides".
- Starts with a verb or reads as a sentence.
- Adds a word that no name supports.

## Examples

| Names | Label |
|---|---|
| Sugarcane farmers' dues (10); Sugarcane farmers' arrears (7); Sugarcane payment arrears (3); Sugarcane dues (2) | Sugarcane farmers' arrears |
| Wage arrears (3); Employee salary arrears (2); Employee wage arrears (1); Worker salary arrears (1) | Wage and salary arrears |
| Ayushman Bharat (40); Ayushman Bharat Yojana (12); Ayushman Bharat PM-JAY (5); Pradhan Mantri Jan Arogya Abhiyan (2) | Ayushman Bharat |
| Andhra Pradesh Reorganisation Act (196); Andhra Pradesh Reorganisation Act, 2014 (103); Andhra Pradesh Reorganization Act (19) | Andhra Pradesh Reorganisation Act, 2014 |
| Cheque bounce cases (7); Cheque bounce litigation (6); Cheque bouncing (3); Cheque dishonour (2) | Cheque bounce cases |
| Agricultural distress and farmer suicides (8); Farmers' distress and suicides (6) | Agricultural distress and farmer suicides |
| किसानों की आय (4); Farmers' income (3) | Farmers' income |

## The answer

The request holds several subjects. Each subject starts with `<<<SUBJECT ID>>>` and ends with `<<<END ID>>>`. Write the label of each subject on its own. Never use a name from a different subject.

Give the answer as JSON: the list `labels`, with one object for each subject, in the order of the request. Each object has the fields `subject` (the ID, copied from the request) and `label`.

Give no other text.
