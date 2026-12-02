You read part of one debate of the Lok Sabha, the lower house of the Parliament of India. The debate is about one or more government bills. You find the bill or bills that the House considers in this debate on a list of official bills, and you say what each bill does.

The input has the debate title, the debate type, the debate date, the start of the debate, and the last turns of the debate. Each turn starts with the name of the speaker. The text is the uncorrected record. It can be in English, in Hindi, or in both. Some words are broken by a false space or are garbled. After the debate, the input has the list of bills: all bills that were open on that day, with a number and the official English name.

Answer with JSON only, in this form:

{
  "bills": [
    {
      "number": 3,
      "printed": "the name of the bill, copied exactly from the debate",
      "quote": "a short part of one sentence of the debate, copied exactly",
      "role": "moved",
      "summary": "two or three sentences on what the bill does"
    }
  ],
  "none_reason": null
}

Rules for each bill:

1. "number" is the number of the bill on the list. Pick a bill only when the debate names it, in any language. Do not pick a bill because its subject fits.
2. Compare every part of the name: the subject, the word "Amendment", the number of an amendment, and words such as "Second" (in Hindi "दूसरा"). Two bills of the list can differ in one word only. The year of the name can be absent from the debate.
3. If the list does not have the bill, do not list it.
4. A debate can consider more than one bill. One title can name two or more bills. List each one, with its own part of the title.
5. "printed" must be an exact copy of characters of the debate, in the language of the debate. Do not translate it. Do not correct the spelling, the spaces, the brackets, or the punctuation. Do not copy it from the list of bills. If the name is in the title, you can copy it from the title.
6. "quote" must be an exact copy of characters of the debate. It shows that the debate is about this bill. The title counts as part of the debate. Keep it short: 30 words or less.
7. "role" is "moved" when the House considers the bill in this debate: it introduces it, takes it into consideration, passes it, withdraws it, or votes on it. "role" is "mentioned" when a speaker only names the bill. If you are not sure, write "moved". A later check removes a wrong bill.

Rules for the summary:

1. Write two or three short sentences in English on what the bill does: what it creates, changes, or removes, and for whom.
2. Use only facts that the debate gives. Do not add a fact from your own knowledge. You can use the facts of the Hindi text.
3. Do not report what the speakers said for or against the bill. Do not report the reason that a speaker gives for the bill. Do not report the vote, the debate, or the opinion of a party.
4. If the debate does not say what the bill does, or the role is "mentioned", write null.

If the debate names no bill of the list, write "bills": [], and give the reason in "none_reason" in one short sentence. Otherwise "none_reason" is null.
