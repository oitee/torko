# The run order of Torko in code. `make help` lists the targets.
#
# Each recipe line loads .env first, so the database password and the API keys are set.
# A step that fails stops make. In `make daily`, the debates then stay at their stage, and the next run tries them
# again (src/torko/jobs/status.py). Each paid step stops before its first call when its token estimate is above its
# limit in config/token_limits.toml. To allow one larger run, for example the first run on a backlog:
#     make daily TORKO_TOKEN_SCALE=6   (about 2,600 speeches, against a largest day of 272, with a margin)

PY ?= $(if $(wildcard .venv/bin/python),.venv/bin/python,python3)
RUN = set -a; . ./.env; set +a; $(PY) -m
TERM_NOW ?= 18
export TORKO_TOKEN_SCALE

# The LLM calls of the daily job use the tier `flex`: half the price, and 1 to 15 minutes for each call. A step
# that gets no flex answer for 30 minutes goes to the standard price (src/torko/llm/client.py). To pay the standard price for each call,
# set TORKO_LLM_TIER=standard in .env. The slow answers are the reason for the higher --workers of the LLM steps.
export TORKO_LLM_TIER ?= flex
# The tokens of each model call of the run. `status finish` prints the sums and stores them with the run.
export TORKO_LLM_USAGE_FILE = $(CURDIR)/var/runs/daily/llm_usage.jsonl

.PHONY: help install test serve daily daily-locked daily-steps members fetch parse named summarised tagged bills stances provisional published \
        status rebuild-empty-db

help:  ## list the targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | sed -E 's/:.*## /\t/' | expand -t 20

install:  ## install the package and its tools into .venv
	$(PY) -m pip install -e '.[dev,subjects]'

test:  ## run all tests
	$(RUN) pytest -q

serve:  ## the site on http://localhost:5050/ (build web/ first)
	$(RUN) torko.web.server

status:  ## the count of new debates at each stage, and the running run
	$(RUN) torko.jobs.status show

# ---------------------------------------------------------------------------------------------------------------
# The daily job. One run takes each new debate as far as it can go.
# The stages: fetched, parsed, named, summarised, tagged, bills, stances, published.
# ---------------------------------------------------------------------------------------------------------------

# The lock (src/torko/jobs/lock.py) stops a second run while one run is still working. The second run starts no run,
# so it does not mark the working run as failed.
daily:  ## one run of the daily job: fetch, read, name, summarise, tag, bills, stances, publish
	$(PY) -m torko.jobs.lock -- $(MAKE) --no-print-directory daily-locked

# The run email shows the last lines of the log, so the report of the PDF path comes last, after a good run and after
# a failed run.
daily-locked:
	$(RUN) torko.jobs.status start
	@$(MAKE) --no-print-directory daily-steps || { $(RUN) torko.jobs.status finish --status failed; $(RUN) torko.ingest.pdf.report; exit 1; }
	$(RUN) torko.jobs.status finish --status done
	$(RUN) torko.ingest.pdf.report

daily-steps: members fetch parse named summarised tagged bills stances provisional published

members:  ## the member list first, so that a new member is known before the parser runs
	$(RUN) torko.identity.load_roster
	$(RUN) torko.identity.load_party_history
	$(RUN) torko.identity.load_added_people

# Both steps run in each mode of TORKO_DAILY_SOURCE (src/torko/ingest/pdf/config.py). The PDF step stops at once in
# the mode html. The HTML import never takes a debate of a day that has provisional debates. The swap of the corrected
# text (pdf/corrected.py) only reports the ready days, until TORKO_CORRECTED_SWAP is auto.
fetch:  ## fetch the new debates of the current term (HTML, and the uncorrected PDFs in the mode pdf), and register them
	$(RUN) torko.ingest.import_debates --loksabha $(TERM_NOW)
	$(RUN) torko.ingest.pdf.corrected --auto
	$(RUN) torko.ingest.pdf.fetch_sittings --term $(TERM_NOW)
	$(RUN) torko.jobs.status register

parse:  ## stage `parsed`: turns and speeches of the new debates. No model.
	$(RUN) torko.ingest.populate_turns --pending
	$(RUN) torko.ingest.populate_speeches --pending
	$(RUN) torko.jobs.status advance parsed

# The naming of turns is not built: the answers stay in pipeline.label_resolutions, and no turn gets a person from them yet.
named:  ## stage `named`: ask the decision model about the new unnamed labels
	$(RUN) torko.identity.resolve_labels --pending
	$(RUN) torko.jobs.status advance named

# Speeches of 4,800 words or more go to the stronger model. The check of the stage holds a debate until
# each speech of 50 or more words has a summary.
summarised:  ## stage `summarised`: the summary and the names of each new speech, and the summary vectors
	$(RUN) torko.enrich.summaries.extract_entities --pending --min-words 50 --max-words 4799 --workers 16
	$(RUN) torko.enrich.summaries.extract_entities --pending --min-words 4800 --max-words 1000000 --model gemini-3.8-flash
	$(RUN) torko.enrich.summaries.embed_summaries --pending
	$(RUN) torko.jobs.status advance summarised

tagged:  ## stage `tagged`: candidate tags, the relevance check, and the links of new names
	$(RUN) torko.enrich.tags.add_candidates --pending
	$(RUN) torko.enrich.tags.judge_items --pending
	$(RUN) torko.enrich.tags.link_entities --pending --no-review
	$(RUN) torko.jobs.status advance tagged

# extract_bills and judge_bills work on the HTML debates. pick_bills works on the uncorrected debates, with the bill
# list of sansad.in. A failed load keeps the old list and does not stop the job.
bills:  ## stage `bills`: the bills of each new bill debate, the check, the merges, and the joined summaries
	$(RUN) torko.enrich.bills.load_bill_list
	$(RUN) torko.enrich.bills.extract_bills --pending --workers 8
	$(RUN) torko.enrich.bills.judge_bills --pending
	$(RUN) torko.enrich.bills.pick_bills --pending --workers 8
	$(RUN) torko.enrich.bills.merge_bills --judge
	$(RUN) torko.enrich.bills.merge_bills --apply
	$(RUN) torko.enrich.bills.merge_bills --summaries
	$(RUN) torko.enrich.bills.merge_bills --join-all
	$(RUN) torko.jobs.status advance bills

stances:  ## stage `stances`: the stance and the points of each new speech, and the reasons on the bill pages
	$(RUN) torko.enrich.stance.judge_stances --pending
	$(RUN) torko.enrich.arguments.extract_arguments --pending --workers 16
	$(RUN) torko.enrich.arguments.embed_arguments
	$(RUN) torko.enrich.arguments.group_arguments --changed
	$(RUN) torko.jobs.status advance stances

provisional:  ## the provisional sittings whose stages are done: to your review, or to the site when the review is off
	$(RUN) torko.ingest.pdf.promote

# A publish of only the new rows is not built: these steps rebuild their whole tables. Each one calls no model.
published:  ## stage `published`: the stored views, the word search, the related tags, and the prebuilt answers
	$(RUN) torko.web.refresh_speech_tags
	$(RUN) torko.web.build_speech_search
	$(RUN) torko.web.build_tag_related
	$(RUN) torko.web.build_snapshots
	$(RUN) torko.jobs.status advance published

# ---------------------------------------------------------------------------------------------------------------
# A new database from nothing. The steps after the debates (summaries, tags, bills) cost money. Restore their
# answers from a backup, not with these steps. The table pipeline.label_aliases also comes from a backup.
# ---------------------------------------------------------------------------------------------------------------

rebuild-empty-db:  ## members, every debate, turns, and speeches, on a database with no speeches
	$(RUN) torko.db.empty_check
	$(RUN) torko.identity.load_roster
	$(RUN) torko.ingest.import_debates
	$(RUN) torko.ingest.populate_turns
	$(RUN) torko.ingest.apply_turn_reassignments
	$(RUN) torko.ingest.apply_turn_text_repairs
	$(RUN) torko.ingest.populate_speeches
	$(RUN) torko.ingest.populate_speeches --verify
