from torko.enrich.stance.judge_stances import TOKENS_PER_PAIR, estimate_tokens
from torko.enrich.tags.judge_items import TOKENS_PER_SPEECH
from torko.jobs import guard

# The largest sitting day of term 18 had 272 speeches of 50 or more words. The rule of the limits: that day, with the
# measured tokens of each unit, times 2, must fit the limit. The numbers are the input of the rule, not counts of the
# live database.
LARGEST_DAY_SPEECHES = 272


def test_the_largest_day_fits_the_limit_of_judge_items(monkeypatch):
    monkeypatch.delenv(guard.SCALE_VARIABLE, raising=False)
    assert LARGEST_DAY_SPEECHES * TOKENS_PER_SPEECH * 2 <= guard.limit("judge_items")


def test_the_stance_estimate_counts_pairs_not_words():
    short, long = {"word_count": 10}, {"word_count": 9000}
    assert estimate_tokens([short, long]) == 2 * TOKENS_PER_PAIR
    assert estimate_tokens([]) == 0


def test_a_day_of_stance_pairs_above_the_limit_stops_before_the_first_call(monkeypatch):
    monkeypatch.delenv(guard.SCALE_VARIABLE, raising=False)
    fits = guard.limit("judge_stances") // TOKENS_PER_PAIR
    assert guard.check("judge_stances", estimate_tokens([{}] * fits))
    try:
        guard.check("judge_stances", estimate_tokens([{}] * (fits + 1)))
    except guard.OverLimit:
        pass
    else:
        raise AssertionError("the stance step did not stop above its limit")
