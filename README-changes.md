# Fork changes: lead-intent scoring

This repo is a fork of [Feashliaa/job-board-aggregator](https://github.com/Feashliaa/job-board-aggregator).
The upstream project is a job board for job seekers: it scrapes seven ATS
platforms, classifies seniority, and serves the result as a static site.

This fork repurposes the same scraper as a **lead source**. Instead of asking
"which jobs could I apply to", it asks "which companies are hiring engineers to
solve the kind of problems a software agency can take on". Every job is scored
on its description for signals of hard backend work, security requirements, and
technical debt, and the output is sorted so the strongest leads come first.

Upstream's `README.md` is unchanged and still describes the base project. This
file covers only what was added or changed on top of it.

## Summary of changes

| Area | Change | Files |
| --- | --- | --- |
| Scraping | Only tech-role titles are kept, matched against a curated title list | `scripts/scraper.py`, `data/tech_job_titles_filtered.csv` |
| Scraping | Full job descriptions are collected from all seven ATS platforms | `scripts/scraper.py` |
| Scraping | iCIMS jobs now carry a real location instead of "Not specified" | `scripts/scraper.py` |
| Scoring | Lead-intent scoring with six keyword buckets, a veto bucket, and score-sorted output | `scripts/scraper.py` |
| Frontend | Scoring mirrored in the browser; vetoed jobs are hidden client-side | `js/lead_intent_scoring.js`, `js/filters.js` |
| Frontend data | `description` and `lead_intent_score` added to the chunk payload | `scripts/scraper.py` |
| Ops | `--max-jobs-per-provider` flag for short test runs | `scripts/scraper.py` |
| Ops | Atomic JSON writes that survive read-only or foreign-owned files | `scripts/scraper.py` |
| Ops | Progress logging reports kept vs dropped counts | `scripts/scraper.py` |
| Tooling | Throwaway scripts used while building description collection | `extract_ats.py`, `description_tester.py`, `test_description_collection.py` |
| Tests | Unit tests for scoring, write safety, and the provider cap | `scripts/tests/`, `tests/` |
| Leads | Post-scrape enrichment: top decision makers per company with email, personal emails and phone through a chain of free-tier providers | `scripts/enrich_leads.py`, `scripts/lead_providers.py` |
| Ops | Daily server run at 18:00 Karachi time with a 3-week job cycle and an evening summary email | `scripts/daily_run.py`, `deploy/` |
| Outreach | Email queue with warm-up caps, one follow-up after 7 days, duplicate protection and a manual stop list | `scripts/outreach*.py` |
| Repo | History rewritten to drop 6 GiB of committed scrape output; gitignore fixed | `.gitignore` |

## 1. Tech-title filter

**What.** `data/tech_job_titles_filtered.csv` holds 1,710 rows of
`SOC_Code,Occupation,Job_Title`. 41 of the occupation groups come from the
O*NET computer and mathematical occupations (Software Developers, Information
Security Analysts, Database Architects, Data Scientists, and so on). A 42nd
group, "Custom Added Tech Titles", holds 61 hand-added short forms such as
`Backend`, `SRE`, `DevSecOps`, `Tech Lead`, `CTO`, `Head of Data`.

At startup `load_tech_titles()` lowercases every occupation name and job title
into one set of 1,446 keywords. `is_tech_role(title)` returns true when any
keyword appears as a substring of the scraped title. Every ATS fetcher calls it
before normalising a job and counts the drops.

**Why.** Upstream indexes over a million jobs across every function. For lead
generation only engineering, data, security and IT roles matter, and the
description collection below costs one HTTP request per job on four of the
seven platforms. Filtering on title first cuts both the request volume and the
output size to the roles that can actually be scored.

**Behaviour to know.** The filter fails open: if the CSV is missing, every
title is kept. Matching is plain substring, so a short custom keyword like
`IT`, `AI` or `Data` will match inside unrelated words. Those three are the
loosest entries in the custom group.

## 2. Description collection per ATS

Upstream only stored titles and locations. Scoring needs the body text, so
each fetcher now populates a `description` field.

| Platform | How the description is fetched | Extra requests |
| --- | --- | --- |
| Greenhouse | `?content=true` added to the board API call; `content` field | none |
| Ashby | Public posting API `api.ashbyhq.com/posting-api/job-board/{slug}`, `descriptionPlain` field; unlisted postings skipped (the GraphQL board query stopped accepting `descriptionPlain` and returned no jobs) | none |
| Lever | `descriptionPlain` plus every `lists[].content` block plus `additionalPlain`, joined | none |
| BambooHR | One call to `/careers/{id}/detail`; reads `description`, `content` or `jobDescription` | 1 per job |
| Workday | One call to the job's `externalPath` detail endpoint; reads `jobPostingInfo.jobDescription` | 1 per job |
| iCIMS | Fetches the job page with `?in_iframe=1` to skip the portal shell, slices the HTML between the `iCIMS_JobContent` div and the `iCIMS_JobOptions` footer, strips `<script>` and `<style>` | 1 per job |
| Paylocity | Fetches the detail page; tries JSON-LD `description`, then the `pageData` blob, then a `job-description` div | 1 per job |

Per-job requests sleep 0.1 to 0.3 seconds between calls so the extra traffic
does not trip the rate limits upstream already tuned worker counts for. All
detail fetches are wrapped in a bare `try/except` so a failed description never
drops the job.

**iCIMS location.** Upstream hard-coded iCIMS locations to "Not specified"
because the sitemap carries no location. Since the job page is now fetched
anyway, two regexes pull the "Job Location" value out of it and pass it through
`enrich_location()` for remote detection and coordinates.

## 3. Lead-intent scoring

`evaluate_lead_intent(job)` in `scripts/scraper.py` concatenates title,
description and company, normalises the text (HTML entities unescaped twice,
zero-width characters removed, tags replaced with spaces, whitespace collapsed,
lowercased) and runs it against seven regex buckets.

| Bucket | Weight | Signal it captures | Examples |
| --- | --- | --- | --- |
| `highScale` | +2 | Concurrency, distributed systems, throughput | distributed systems, rate limiting, worker threads |
| `dataIntegrity` | +2 | Pipelines, sync, transactional guarantees | data ingestion, schema migrations, audit trail |
| `hardSecurity` | +3 | Auth, tenancy, webhook and identity controls | multi-tenant isolation, OAuth 2.0, row-level security |
| `technicalDebt` | +4 | Legacy, rewrites, urgency, founding-stage pressure | technical debt, legacy monoliths, zero to one |
| `manualArchitecture` | +2 | Single-word architecture terms | gRPC, Kafka, RBAC, ACID |
| `teamStack` | +2 | Stacks and roles the drawnonward team covers (a fit signal) | React, Node.js, Next.js, Nuxt, Vue, React Native, Flutter, Go, .NET, QA automation, DevOps, UI/UX, project management |
| `noiseFilter` | -10 and veto | Low-value or no-code work | Webflow, WordPress, landing page, thin wrapper, Zapier |

Per bucket the Python scorer adds `weight × min(hits, 3)`, so a description
that mentions three distinct technical-debt phrases scores 12 from that bucket
alone. The noise bucket adds a flat -10 and sets `is_excluded`.

`clean_job_data()` now runs the scorer on every job after the upstream
title/url/company checks. Jobs flagged by the noise bucket are dropped and
counted under a new `low_signal` reason. Survivors get three new fields,
`lead_intent_score`, `lead_intent_matches` and `lead_intent_terms` (the
phrases each bucket matched), and both the full output and
the frontend chunks are sorted by score descending, then company, then title.

**Why these weights.** Technical debt is weighted highest because a company
admitting to a legacy rewrite is the most direct buying signal for outside
engineering help. Security is next because it is rarely optional and rarely
done in-house by small teams. Scale and data work are broad enough that they
earn points but do not decide the ranking on their own. The noise bucket is a
veto rather than a penalty because a Webflow or WordPress role indicates a
company that buys marketing sites, not systems work. `teamStack` sits with the
smaller buckets: two stack hits (4 points) are enough to reach the shortlist on
their own, but a stack match never outranks a real pain signal. The browser
copy in `js/lead_intent_scoring.js` does not include it.

## 4. Frontend changes

- `js/lead_intent_scoring.js` is a browser-side copy of the buckets and
  weights, exporting `evaluateLeadIntent()`.
- `js/filters.js` imports it and drops any job whose title or description
  hits the noise bucket, in addition to the existing filters.
- `FRONTEND_FIELDS` in the scraper now includes `description` and
  `lead_intent_score`. Descriptions are tag-stripped and truncated to 1,500
  characters before chunking to limit payload growth.

The browser scorer is intentionally simpler than the Python one: it adds the
bucket weight once per matched bucket with no hit multiplier. The two therefore
return different numbers for the same job. See the test status below.

## 5. Pipeline and operational changes

- **`--max-jobs-per-provider N`.** `fetch_all_jobs()` stops collecting once a
  platform has yielded N jobs and cancels the boards still queued, so the cap
  also bounds run time; a full run with description fetching takes many hours.
  Which boards make the cut varies between runs, since the company list is a set.
- **`write_json_file()`.** Every JSON write in the scraper goes through a
  temp-file-then-`os.replace` helper. This was added after runs on the Ubuntu
  instance failed to overwrite output files that had been left read-only or
  owned by another user by an earlier run. The helper also raises a clear
  `RuntimeError` instead of a bare `PermissionError`.
- **Progress logging.** Per-company lines are gone. Progress is printed at
  powers of two, every 250 companies, and at the end, as a single line of kept
  tech jobs, dropped non-tech jobs and inactive companies. The final summary
  reports the same split.
- **Comment cleanup.** Stale browser-console snippets and inline comments were
  removed from the scraper while editing.

## 6. Throwaway scripts in the repo root

These were used while working out how each ATS exposes descriptions. They are
not part of the pipeline.

- `extract_ats.py` prints one sample job per ATS from the last
  `scripts/output/all_jobs.json`. The path is hard-coded to
  `/home/ubuntu/job-board-aggregator`.
- `description_tester.py` is a template for probing detail endpoints with
  placeholder slugs.
- `test_description_collection.py` is the same probe with real BambooHR,
  Workday and iCIMS examples filled in. The BambooHR and iCIMS endpoints it
  targets are not the ones the scraper ended up using.

## 7. Tests and current status

| Test | Result on 2026-10-11 | Note |
| --- | --- | --- |
| `scripts/tests/test_lead_intent_scoring.py` (2 tests) | pass | Run from `scripts/` with `requests` installed |
| `scripts/tests/test_scraper_io.py::test_overwrites_read_only_existing_file` | pass | |
| `scripts/tests/test_scraper_io.py::test_fetch_all_jobs_respects_per_provider_limit` | **fail** | The fake fetcher returns a 3-tuple, but fetchers now return 4 values including the dropped count |
| `tests/lead_intent_scoring.test.js` noise veto | pass | Needs `node --experimental-default-type=module --test`, or a `package.json` with `"type": "module"` |
| `tests/lead_intent_scoring.test.js` manual architecture +2 | **fail** | Expects 2, gets 5. The sample text also matches `role-based access` in `hardSecurity` (+3) |

Run the Python tests from the `scripts/` directory so `scraper` is importable:

```
cd scripts && python -m unittest tests.test_lead_intent_scoring tests.test_scraper_io
```

## 8. Repository housekeeping

The pipeline was run on an Ubuntu instance from July to October 2026 with a
local job that committed a daily "Trend snapshot". Those commits included
`data/all_jobs.json.gz`, which gzip cannot delta-compress, so 65 snapshots grew
the history to 6 GiB and GitHub refused the push. On 2026-10-11 the history
was rewritten with `git filter-repo` to remove `data/` from every commit, the
data-only snapshot commits were pruned, and the tracked inputs upstream relies
on (company lists, salary shards, `locations.json`, `trends/daily.jsonl`) were
re-added in a single commit. `.gitignore` now excludes `data/*.json.gz`.

## 9. Lead enrichment step

`scripts/enrich_leads.py` runs after the scraper and turns the scored job list
into a contact list of decision makers. It groups `all_jobs.json` by company,
ranks companies by best `lead_intent_score`, then total score, then job count,
and enriches the top N (default 40 with a best score of 4 or more). For each
company it keeps the top `--people` (default 3) decision makers: C-level and
founders regardless of function, plus VP, head and director roles in
engineering, technology or product. It also keeps up to `--hiring` (default 2)
people who run hiring: HR, people and talent leaders and talent-acquisition
leads first, then engineering managers. Recruiters, coordinators and HR
business partners are left out.

### Providers

All optional. A provider is used only when its key is in `.env`, and every
credit-spending call is counted in `scripts/output/provider_quota.json` so the
free allowance is never exceeded across runs. A 401, 402 or 403 disables
that provider for the rest of the run. A 429 is retried with exponential
backoff (about 2, 4, 8, 16 and 32 seconds, or the server's `Retry-After`) and
disables the provider only if it persists or the reset is more than 90 seconds
away, as with Tomba's daily limit. DuckDuckGo rate limits back off 15, 30 and
60 seconds; an empty result page is retried once.

| Provider | Env key | Free tier (Oct 2026) | Used for |
| --- | --- | --- | --- |
| DuckDuckGo | none | unlimited, rate-limited | company site, LinkedIn results |
| Brave Search | `BRAVE_API_KEY` | $5 credit/mo, about 1,000 queries | same, when DDG blocks |
| Apollo | `APOLLO_API_KEY` | people search free; about 75 enrichment credits/mo | names and titles at the domain; work and personal emails |
| Hunter | `HUNTER_API_KEY` | 50 credits/mo, verify = 0.5 | domain search with pattern, email finder, verifier |
| Tomba | `TOMBA_API_KEY` + `TOMBA_SECRET` | 25 searches + 50 verifications/mo; 2/min and 5/day per endpoint (verifier 10/day) | domain search, email finder, verifier, phone finder |
| ZeroBounce | `ZEROBOUNCE_API_KEY` | 100 verifications/mo | verifying guesses |
| GitHub | `GITHUB_TOKEN` optional | 60 req/h, 5,000 with token | public profile emails |
| OpenRouter | `OPENROUTER_API_KEY`, optional `OPENROUTER_MODEL` (comma list, best first) | 50 req/day across free models, 1,000 after a lifetime $10 credit purchase | filtering candidates, reading team pages |

Snov.io, Lusha, RocketReach and Kaspr were considered and left out: none of
them offers API access on a free plan.

### Per company

1. Website domain from Clearbit's free company lookup, else from a search,
   skipping job boards, social sites and data brokers.
2. Candidates from Brave (first, when keyed) and `SEARCH_BACKENDS` LinkedIn
   results (DuckDuckGo refuses datacenter addresses; `none` skips it), Apollo people
   search, and Hunter or Tomba domain search when fewer than `--people`
   decision makers were found so far. One more Apollo search looks for the
   hiring contacts, and one more LinkedIn search only when Apollo finds fewer
   than `--hiring`. Records for the same person are merged.
3. Published emails and phones from the company's home, contact, about, team
   and leadership pages.
4. One OpenRouter call to drop non-buyers and add people named with a senior
   technical title in the site text. Emails and ids already attached by
   providers are kept through this step. The call goes to the best model in
   the chain that is not resting; a busy or empty-answering model rests 30
   seconds (or its `Retry-After`), doubling each time it fails again, and a
   retired model sits out the run.
5. For each decision maker, the email waterfall stops at the first source at
   or above `--min-confidence` (default 70):

   | Source | Confidence |
   | --- | --- |
   | verified by ZeroBounce, Hunter or Tomba | 95 |
   | exact address on the company site | 90 |
   | GitHub public profile | 85 |
   | Hunter or Tomba finder | provider score |
   | Apollo enrichment, with personal emails | 80 |
   | pattern guess, pattern confirmed or from a provider | 60 |
   | pattern guess, inferred from site addresses | 40 |
   | pattern guess, default `first.last` | 25 |

   Anything below 95 is then verified if a verifier has quota left. A valid
   result becomes 95, a catch-all domain becomes 55, a hard bounce moves to
   the next pattern guess, up to three.
6. Phone: a direct number from the provider record, else Tomba's phone finder
   when the email is at least a confirmed-pattern guess, else the company
   line, labelled `company line`.

### Output

`scripts/output/leads.csv`, one row per person, with `email_confidence`,
`email_status` (which sources and verifiers were involved), `personal_emails`,
`phone` and `phone_type`. `leads.json` has the same plus candidate counts and
the detected address pattern. Progress is cached in `enrich_cache.json`;
rerunning resumes, `--fresh` starts over. The run ends with a per-provider
usage table against the free caps.

### What free tiers can and cannot do

Direct mobile numbers are not available through any free API. What arrives is
direct lines that Hunter, Tomba or Apollo happen to carry, Tomba phone-finder
hits, and otherwise the company switchboard. Hunter's 50 credits cover about
15 companies of finder calls a month; after that, emails come from search,
GitHub, Apollo and verified pattern guesses. Expect 40 to 60 decision makers
with a credible email per month on free tiers, and a company line for every
company. Caps can be raised with `CAP_<PROVIDER>` once credits are bought.

```
pip install ddgs
cp .env.example .env    # fill in what you have
python scripts/enrich_leads.py --top 40 --min-score 4 --people 3
```

Tests: `scripts/tests/test_enrich_leads.py` covers ranking, parsing, decision
maker selection, pattern guessing, the waterfall and verification logic with
fake providers, and the quota tracker. No network needed.

## 10. Daily run on the server

`scripts/daily_run.py` runs the pipeline once a day on the Oracle instance and
emails a summary. systemd starts it at 18:00 Asia/Karachi
(`deploy/jba-daily.timer`), which is 8 or 9 AM in New York. The full plan is in
`docs/outreach-plan.md`; section 11 covers the outreach steps.

Each step is a child process with its own log and timeout. A failed step never
stops the summary, and a crash still sends a short email with the error.

| Step | What it does | When |
| --- | --- | --- |
| outreach | sends the day's emails from the outreach queue | once `scripts/outreach.py` exists |
| topup | spends finder and verifier credits on the next leads in line | once `scripts/outreach.py` exists |
| scrape | `scraper.py --source automated --max-jobs-per-provider 1500` | when the job cycle is due |
| merge | `merge_data.py` | after a successful scrape |
| enrich | `enrich_leads.py`, resuming from its cache | every day |
| ingest | loads the day's leads into the outreach queue | once `scripts/outreach.py` exists |

**Job cycle.** A scrape runs when the last successful one is 21 days old
(`CYCLE_DAYS`), or sooner when the email queue has nothing left to send or
verify, but never within 7 days of the previous one (`CYCLE_MIN_DAYS`).
`--force-scrape` overrides it once.

**Enrichment.** Until the outreach module exists, enrichment runs as before:
the top 40 companies, spending provider credits itself. Once it exists,
enrichment runs `--discover-only --top 0`: every company at score 4 or more,
free sources only, at most 110 minutes a day, resuming the next evening from
its cache. Credits are then spent by the outreach top-up, just ahead of
sending.

**Summary email.** Steps and timings, the job cycle, the scrape per ATS, the
shortlist, enrichment results, people ready to email, free-tier usage and
warnings, with the day's leads CSV attached. SMTP settings and the recipient
live in `.env` (`SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASS`,
`SMTP_FROM`, `SUMMARY_TO`); all other settings are listed in `.env.example`.

**Files**, all under the gitignored `scripts/output/`:

- `runs/YYYY-MM-DD.json`: the run record (steps, cycle, summary, email status)
- `runs/YYYY-MM-DD.summary.txt`: the summary as text, written even without SMTP
- `runs/YYYY-MM-DD.leads.json` and `.leads.csv`: the day's leads
- `logs/daily-YYYY-MM-DD.log` and one `logs/daily-YYYY-MM-DD.<step>.log` per step

Runs and logs older than 90 days are deleted.

Install on the server (Ubuntu, Python 3.11 or newer), as the normal user:

```
git pull
bash deploy/install.sh
nano .env                                   # SMTP_* and SUMMARY_TO
.venv/bin/python scripts/daily_run.py --test-email
sudo systemctl start jba-daily.service      # first run now; the timer takes over after
journalctl -u jba-daily -f
```

Other commands:

```
python scripts/daily_run.py --skip scrape,merge --no-email --print   # quick run on existing data
python scripts/daily_run.py --resend --date 2026-10-28               # mail a stored summary again
systemctl list-timers jba-daily.timer                                # next run time
```

Smaller changes that came with it: `scraper.py` writes `collected_jobs` and
`removed_jobs` to `metadata.json`. `enrich_leads.py` gained `--top 0` for every
company, `--discover-only`, `--cache-max-age-days` and `--max-minutes`, and
records `email_pattern_source` per company.

Tests: `scripts/tests/test_daily_run.py` covers the cycle rule, summary
numbers, run records, email building, config parsing and the step runner, and
`test_enrich_leads.py` gained cases for the new flags. No network needed.

## 11. Outreach queue and sending

`scripts/outreach.py` is the email queue. `daily_run.py` calls three of its
steps every evening (`run`, `topup`, `ingest`); the rest are commands you run
by hand on the server. Sending goes through the SMTP account in `.env`. Zoho's
free plan has no IMAP, so nothing reads the inbox: replies, unsubscribes and
bounces are reported with `stop`.

**Modes** (`OUTREACH_MODE`). `off` sends nothing and spends no credits.
`review` writes each email as an `.eml` file to
`scripts/output/drafts/YYYY-MM-DD/` and spends verification credits. `send`
delivers through inboxes that are `ready`. The copy is under **The email**
below.

**Each evening:**

1. `run`: follow-ups that are due go first, then first emails, within each
   inbox's warm-up cap (`OUTREACH_WARMUP=5:7,10:7,20`: 5 a day for a week, 10
   for a week, then 20). Weekdays only in `OUTREACH_DEFAULT_TZ`, 60 to 180
   seconds apart. Drafts count toward the cap, so `review` shows exactly what
   `send` would do.
2. `topup`: Hunter, Tomba, Apollo and ZeroBounce credits go to the next people
   in line until the queue holds `OUTREACH_TOPUP_DAYS` (3) days of sends. One
   person per company is tried at a time, most senior first; a personal address
   is used only when the work address cannot be verified. A finder's own score
   (Tomba's 99, say) never counts as verified on its own: the address is checked
   by a verifier before it can be sent to.
3. `ingest`: the day's `leads.json` goes into `scripts/output/outreach.db`,
   with up to three of the company's job postings (full text) stored next to
   each person, the ones someone on the team fits first.
   A verified address is never replaced by a weaker guess. The queue is written
   to `runs/YYYY-MM-DD.queue.csv` (attached to the summary) and the database is
   copied to `scripts/output/backups/` (14 kept).

**Who gets a first email.** A verified address (confidence 90 or more), a
company whose job was still listed in the latest scrape, and a posting someone
on the team fits. The decision maker goes first (the most senior, an
engineering buyer first). Nobody else at that company is emailed for 90 days,
with one exception: 3 days later (`OUTREACH_SECOND_CONTACT_DAYS`, 0 turns it
off) the person who runs hiring gets the same kind of first email, with its own
follow-up. The top-up verifies their address during those 3 days. Someone who
runs hiring is emailed first only once the top-up has tried every decision
maker there and found no address. A reply or unsubscribe from anyone at the
company, reported with `stop`, cancels every pending email there. The summary
lists the next run's second contacts; to hold one back, run `stop EMAIL
--reason other`. Never role addresses (info@, sales@, ...), never the sending
domain, never a stopped address or domain.

**The team and the match.** `data/talent.json` lists the people we can offer.
It is gitignored because the repo is public; copy it to the server like
`.env`. Without it no first email is written and the summary says so.

```json
{"people": [
  {"name": "...", "family": "engineering", "role": "full-stack engineer", "years": 8,
   "skills": ["Node", "Next.js", "React", ".NET"]},
  {"name": "...", "family": "qa", "role": "QA engineer", "years": 5,
   "skill_years": {"test automation": 5, "manual testing": 2}},
  {"name": "...", "family": "devops", "role": "DevOps engineer", "years": 9, "skills": []},
  {"name": "...", "family": "design", "role": "UI/UX designer", "years": 5, "years_text": "5+ years"},
  {"name": "...", "family": "pm", "role": "project manager", "years": 10}
]}
```

`scripts/outreach_match.py` reads the posting's title for the kind of role
(engineering, mobile, QA, DevOps, UI/UX design, project management) and its
text for the roster's skills. Product Manager is not project management, and
graphic, interior or architectural design is not UI/UX. Engineering and mobile
postings need at least one skill named in both the posting and a person's list;
the person with the most shared skills is offered, then the most years. A
backend posting counts only Node, Go and .NET. Adding skills to a DevOps or
design person turns on the skills sentence for them. A company is skipped,
before any credit is spent on it, when nobody fits (`no_roster_match`), when
the posting asks for more than 3 years above the person's (`years_gap`; a
company's own "14 years of experience" is ignored), or when it needs someone on
site: residency, clearance, in-office, or hybrid outside a remote location
(`location_blocker`), or when the posting is not in English (`not_english`:
under 5% of its words are "the", "and", "you" and the like, about a fifth of
any English posting).

**The email.** Subject `<job title> at <company>`, or `Your <job title> role`
when that runs past 6 words. The first email:

```
Hi <first name>,

I read your <job title> posting. Here is how a senior <role> on my team lines
up with it:

- You asked for "<their words>". They build with <shared skills>.
- You asked for "<N+ years of ...>". They have <years>.

They can join your team through drawnonward within a week. You interview them
first, and you only pay for the weeks you keep them.

SayHisaab's founder and CEO, Zain Raza, hired tech leads through us and said
they went "above and beyond what was expected."

Want me to send their CV?
```

The quotes are the posting's own words. Ingest keeps the posting lines that
name a roster skill or a years requirement (`lines` in the job snapshot). The
email quotes the clause around the skill and stops at the next comma, "with",
"using" or "built", so it never quotes what the roster cannot back up
("distributed systems", "GraphQL"), and never a bare skill name ("Go", or
"and React" from the end of a list). A years line is quoted up to the word
"experience", and only when the person has at least that many years. With nothing
to quote, the line reads "We have a senior <role> with <years> of experience,
including <shared skills> from your posting." QA names one skill with its own
years; "senior" is used from 5 years up. The person is never named in the email, and the roster needs no names;
the summary's Offered column shows the profile the email pitched. The follow-up, 7 days later in the same
thread:

```
Hi <first name>,

Following up on your <job title> role. From the posting, the work involves
<phrase>, which is hard to put on hold.

While you look for the right full-time hire, the <role> I mentioned can take
work off your team from the first week, for a few weeks or for the long term.

When SayHisaab hired tech leads through us, its founder wrote that they
"seamlessly integrated into our company culture right from the start."

How it works: https://drawnonward.org/services/tech-leads-for-hire/

Reply "CV" and I will send it over.
```

**The AI check.** Before an email is sent or drafted, a small Gemini model
(`OUTREACH_REVIEW_MODEL`, default `gemini-3.5-flash`, then
`gemini-3.5-flash-lite` once the first model's free daily allowance is spent;
key in `GEMINI_API_KEY`) reads it and holds it back if a quote is no real
requirement or reads cut off, an answer boasts about something trivial
("HTTP"), a name or company looks wrong, or a sentence is broken. A first email
whose quotes are blocked is rewritten with the plain offer line and read again.
A held email is listed in the summary with the reason and read again at the
next run. Without a key, or when Gemini cannot be reached, nothing is sent.
`OUTREACH_AI_REVIEW=0` turns the check off.

Every email ends with the signature (`SENDER_NAME` or the inbox display name,
`SENDER_TITLE` with the agency, `SENDER_WEBSITE`) and nothing after it. The HTML part is
the same text in Arial with that signature: no images, no tracking and no
List-Unsubscribe header, which would make Gmail show a mailing-list button.

The sentence about the posting is used only for engineering and DevOps roles,
and only when a bucket matched an unambiguous phrase: "technical debt" or
"legacy monoliths" count as rework, "zero to one" and "production-ready" do not,
and "ACID" counts only next to "transaction". The company name is taken from
the posting when the posting names itself (`getzuma` becomes `Zuma`,
`reflectionai` becomes `Reflection AI`, `srsdistribution` becomes `SRS
Distribution`); otherwise slug names are cleaned up and all-caps names are
softened (`OPENLANE` becomes `Openlane`).

**Nobody is emailed twice.** Before a first email the address, the person,
their LinkedIn profile and their name at the company domain are checked against
everything already sent. Addresses are compared as mailboxes: case, `+tags` and
Gmail's dots are ignored, so `Jane.Doe+jobs@gmail.com` and `janedoe@gmail.com`
are the same person. The database also refuses a second first email to the same
mailbox or person and a second follow-up in a thread, so even a bug or two runs
at once cannot double-send. A follow-up goes 7 days later
(`OUTREACH_FOLLOWUP_DAYS`), once, to the address of its first email, as a reply
in the same thread.

**Stopping follow-ups.** When someone replies, unsubscribes or bounces:

```
.venv/bin/python scripts/outreach.py stop jane@acme.com                    # replied (the default reason)
.venv/bin/python scripts/outreach.py stop bob@beta.io --reason unsubscribed
.venv/bin/python scripts/outreach.py stop --file stop.txt                  # one address per line, # comments
.venv/bin/python scripts/outreach.py stop @acme.com --reason other         # a whole company
.venv/bin/python scripts/outreach.py unstop jane@acme.com                  # undo
```

A stop cancels the pending follow-up and blocks the address, and every other
address known for that person, for good. It takes effect immediately, even
during a run. The summary lists the follow-ups due at the next run so you can
stop anyone who already replied, and it shows what you stopped since the last
run. Unsubscribes must be honoured within 10 business days. Three reported
bounces in 7 days, or more than 3% after 20 sends, pause the inbox until
`resume`.

**Inboxes.** `add-inbox --address ... --display-name ...` registers one as
`pending` and tests the SMTP login. A pending inbox drafts in `review` mode.
`ready ADDRESS` tests the login again, marks it `ready` and starts its warm-up
from day 1; only ready inboxes send. `pause`,
`resume [--restart-warmup]` and `list-inboxes` manage them. The password stays
in `.env`; the database stores only the name of the key (`--pass-env`,
default `SMTP_PASS`).

**Status.** `outreach.py status` prints inboxes, the queue, follow-ups due in
the next 7 days, and totals for today, the last 7 days, the month and the year
(first emails, follow-ups, reported replies and bounces, unsubscribes,
companies). `status --stopped` lists every stopped address.

Once `scripts/outreach.py` exists, `daily_run.py` switches enrichment to
discovery only, so credits are spent by `topup` just ahead of sending. In
`off` mode nothing spends credits; use `review` to see the queue fill.

Tests: `scripts/tests/test_outreach.py` covers each duplicate rule, the stop
list, follow-ups, warm-up caps, weekend holds, review drafts, SMTP failures,
the top-up, the roster match and its gates, and the copy checks. No network
needed.

## Running a scrape

```
pip install -r requirements.txt
python scripts/scraper.py --source manual --max-jobs-per-provider 200
```

Output lands in `scripts/output/`. `all_jobs.json` is sorted by
`lead_intent_score` descending, so the top of the file is the lead list.
