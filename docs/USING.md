# Using the SEC EDGAR skill in Claude.ai

For analysts. One page.

## What it does

It reads companies' SEC filings as they stand on sec.gov at the moment you ask, and answers from them: comp-set
multiples, why margins and enterprise values moved, ratios, any note or number in a filing, insider trades, what
changed since last year. Every answer ends with the filing it came from (form, date, accession number, link), so
a figure can be traced.

## How to ask

For anything a company has said in a filing, just ask: "What is Oshkosh saying about tariffs?", "Why did Deere's
margins fall?", "How has Caterpillar's view of dealer inventory changed over five years?", "What are the main
customers and risks?". Claude pulls the passages that answer it from the latest annual report, quarterly report
and earnings release, answers in its own words, and shows which filing each point came from. Unlike a web search,
the text is the company's own filing as it stands on sec.gov today, not an article about it.

For numbers and comp sets:

Say it the way you would to a colleague. These all work:

- "Comps for a regional HVAC distributor, about $300M revenue. Multiples and what happened to margins."
- "Valuation date June 30, 2019. Guideline companies: Boston Beer, Craft Brew Alliance, Molson Coors,
  Constellation. EV/EBITDA and debt/EBITDA using only what was public then. Prices: SAM 377.76, ..."
- "What are CAT, DE and AGCO saying about dealer inventory?"
- "Does Deere have any pension underfunding? What is its operating lease liability?"
- "What did Terex pay for REV Group, and at what multiple?"
- "Give me the comp pack in Excel."

Four things make the answer better:

1. **Give the valuation date.** With one, only filings public by that date are used. Without one, you get the
   latest filings.
2. **Give share prices from the firm's licensed source**, as of the valuation date. Filings hold no prices. If
   you give none, Claude uses an unofficial web source and says so: fine for a first look, not for a report.
3. **Name companies however you like.** Tickers, names, misspellings and companies since taken over all work.
   Check the company name in the answer is the one you meant.
4. **Ask for Excel when you want a workpaper.** The workbook has live formulas, the lines that went into each
   EV, a Flags sheet and every source.

## What to check before a number goes in a report

The tool reports filed figures. Judgment stays with you.

- **EBITDA is unadjusted**: reported operating income plus D&A. One-time items are quoted for you, not removed.
- **Read the flags.** They say when a figure is not what it looks like: an acquisition inside the period (not pro
  forma), a 53-week year, a recast after a spin-off, a finance arm inside the debt, a deal that closed after the
  share count, a merger proxy on file (the price is then a deal price), a P/E resting on a one-off gain.
- **Read "Lines used for EV".** It lists the debt and cash lines for each company. Operating leases are left
  out; finance leases stay in where the balance sheet shows them as debt.
- **Shares are basic**, from the filing's cover page: no options, RSUs or convertibles.
- **Banks, lenders and insurers get no EBITDA or EV.** The answer says what to use instead.

## What it cannot do

- Share prices, betas, discount rates, equity risk premiums, control premiums, analyst estimates: none are in
  SEC filings. It will say so.
- Private companies, and foreign companies that do not file with the SEC.
- Filings before about 2010 as numbers (there is no tagged data that old). It can still read them as text.
- Adjusted EBITDA as a company defines it, except by quoting the company's own earnings release.

## Your email and the SEC

The SEC asks every automated reader to say who it is. The skill carries one shared contact line for the firm, and
that is all it needs. If you tell Claude your work email ("my email is ..."), your own address is used for that
chat instead. It goes only to sec.gov, is not stored after the chat, and must be at the firm's domain.

## When something goes wrong

- **The first answer in a chat takes a little longer**: it is setting up, from files the skill carries (seconds;
  up to two minutes only if the sandbox has to download a large package). Later answers are faster.
- **"The SEC is limiting requests"**: everyone in the firm shares the same connection to sec.gov. Wait a minute
  and ask again.
- **Anything else**: ask Claude to "run the doctor" and send the output to whoever looks after the skill. It
  shows what is blocked or missing and holds no private information.

A wrong number is the most useful thing you can report. Send the company, the figure, and what the filing says.
