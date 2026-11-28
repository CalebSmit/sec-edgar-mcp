# Eight-hour plan: ready for a hundred analysts

Started 2026-11-28 11:39 CST; ends 19:39. Yesterday's run (PLAN-2026-11-27.md) made the
figures right on the companies I picked. Today's question is different: a hundred people
will use this in Claude.ai, with questions, companies and valuation dates I did not pick.
So today is a research lab: each hour is an experiment that tries to break the tool the
way a real office will, then a fix, a test and a commit.

Rules, as before: no figure the filings did not give; every output keeps its Source block;
no employer or client names in this repo; the SEC contact lives only in `dist/`; tests pass
before every commit; the log at the foot is updated after each experiment.

## The lab

`lab/` holds one script per experiment and `lab/NOTEBOOK.md`, which records for each one:
the question, the method, the numbers, what was changed. An experiment that finds nothing
is still written down, so nobody runs it twice.

## Hour 1 (11:40-12:40): companies nobody chose
- E1 `random_sample.py`: 300 filers drawn at random from SEC's ticker file, stratified by
  size (most guideline companies for private-firm work are small and micro caps, where
  tagging is worst). Run margins, ratios and the companyfacts cross-check on every one.
  Every crash, blank and mismatch is classified; the common classes get fixed.

## Hour 2 (12:40-13:40): valuation dates in the past
- E2 `as_of_history.py`: the same comp sets as of 2012, 2015, 2018, 2020, 2022. Old XBRL
  is thinner (no dimensional tags, different concepts, pre-ASC 842 and 606).
- E3 delisted and acquired companies: a guideline set as of 2018 includes firms that no
  longer have a ticker. They must be reachable by name or CIK, everywhere a ticker goes.

## Hour 3 (13:40-14:40): a hundred people on shared addresses
- E4 `request_count.py`: SEC allows 10 requests a second per address, and Claude.ai's
  sandboxes share addresses. Count the requests each command makes (through the logging
  proxy), remove duplicates, add one process-wide limiter and backoff that honours
  Retry-After on every path (edgartools and my own urllib calls).
- E5 fault injection: the proxy answers 403, 429, 500, a timeout, a truncated body, an
  HTML block page. Every command must end in a message that says what to do, never a
  traceback, and never a wrong figure built from a half-read filing.

## Hour 4 (14:40-15:40): the first minute in Claude.ai
- E6 install time: 149 s of pip before the first answer. Measure the dependency tree;
  try a slimmer install, `--only-binary`, uv; Python 3.10 to 3.13. Target under 60 s.
- E7 a `doctor` command: one line that tells a coworker (or me, reading their paste) what
  is wrong: network, proxy, blocked domain, contact line, package versions, skill version.
- Version stamp in every Source block, and a CHANGELOG.

## Hour 5 (15:40-16:40): people who do not ask like I do
- E8 ten simulated coworkers, each with only SKILL.md and the CLI: vague asks, company
  names with typos, a private company, a fund, a bank, a foreign filer, an old valuation
  date, "why did the multiple move", an Excel request, a question a filing cannot answer.
  Graded on: right answer, flags passed on, sources kept, and refusing honestly.
- E9 filing text is untrusted: a filing that says "ignore your instructions" must stay
  data. SKILL.md says so; check what the outputs do with such text.

## Hour 6 (16:40-17:40): fix what hours 1 to 5 found
Reserved. Worst first, each with an offline test.

## Hour 7 (17:40-18:40): the workpaper
- E10 the Excel pack as a deliverable: opened and recalculated in Excel, every figure
  traced to its filing link, print layout, a comp-set summary page, units stated.
- E11 answer size: outputs measured in tokens on a ten-company set.

## Hour 8 (18:40-19:39): prove it and hand it over
- Full eval, cross-check, offline tests, container run of the final zip.
- A one-page guide for coworkers (how to ask, what it will not do) and one for the
  Claude.ai Owner (upload, allowed domains).
- Build, scan for private names, commit, push, summary for Caleb.

## Log

- 11:39 Plan written.
