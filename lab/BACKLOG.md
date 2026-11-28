# Backlog from the simulated coworkers (E8), 2026-11-28

Worst first. Struck through when fixed.

Numbers
1. Lease liabilities counted as debt: Watsco (current portion + "Total long-term obligations" = leases), Boston Beer 2019
   (CapitalLeaseObligations tags labelled "lease liabilities"). Footnote says "(no leases)".
2. Revenue gross of excise tax (brewers: "Sales" then "Excise taxes" then "Net sales").
3. Short-term investments left out of cash (Watsco's $200M of CDs).
4. Share count older than a stock merger that closed before the valuation date (DNOW): flag it.
5. Interest coverage blank when interest is a net line (5 of 7 distributors).
6. financials LTM mixes sign conventions between 10-K and 10-Q for a line (interest income).
7. Constellation: P/E non-operating warning did not fire (equity-method loss below pretax); D&A used "Depreciation" only.
8. CAT "Preferred + NCI" of -1 added into EV.
9. Captive finance debt in EV (CAT, DE, CNH) only flagged in the Read me: flag on the multiples output.

Output
10. Debt "Lines used" not printed by multiples or pack (SKILL.md tells Claude to check them).
11. pack: flags duplicated, double full stops, no Source block, sheet list omits Read me, P/TBV not in workbook.
12. Workbook: no valuation date, price date or price source; headers like bps_Gross margin and accession_number;
    flags not on the multiples sheet; share count date missing.
13. Yahoo prices: float noise (336.9500122), no per-ticker source and date.
14. facts: "1.057e+09 Unit_USD", "U_shares" units.
15. Notes: "EBIT / interest is high" printed beside a negative value; share-class "100x" warning false for
    Constellation; TAP's blank coverage unexplained; CNH blank FCF unexplained.
16. One-time quotes cut at 360 characters, at the amount.
17. MD&A quote headings that are table debris ("FirstSecondThirdFourth").
18. notes: tables dropped for Deere's 10-K pension and lease notes; lessor note returned for "leases".
19. footnotes: --max silently capped at 25; mojibake in a separator.

Finding things
20. search: a person named Kubota led; "caterpiller" not found (no typo tolerance); a former 20-F filer shows
    "none on EDGAR" (filings default form 10-K).
21. read/footnotes --which <filed date> fails for 8-Ks (matches period only); two 8-Ks on one day: wrong one, silently.
22. financials has no --as-of or --which.
23. Newer earnings 8-K than the latest 10-Q (Deere): say so.
24. 8-K events all labelled "material agreement".

Instructions (SKILL.md)
25. Prices at a past valuation date: ask or proceed; what the Yahoo fallback does.
26. Comp set for a private subject: adjacent SIC codes, size gap.
27. pack timing honest (about 30 s a company cold); pack vs margins overlap.
28. EV adjustments from facts first (funded status, lease liabilities), not notes.
29. "What are they saying about X": fulltext then footnotes on the earnings 8-K by accession; exact phrase, try plural.
30. Check events between the last 10-Q and the valuation date; gross vs net revenue; acquisition multiple via
    ratios "<target>" --as-of.
31. Executive pay: the Summary Compensation Table is not reachable; say which figure was found.

# Round two (three more simulated coworkers on the 12:59 build)

Also from the lab: edgartools 6.4.0 needs Python 3.11; on 3.10 the pinned install fails (5.62.1 installs and the
five commands tried work).

Numbers
40. A 16-week first quarter (Jack in the Box, most restaurants): "no year-to-date column", company dropped from
    multiples and the workbook without a word on the sheet; financials YTD table empty; quarters and history skip it.
41. Free cash flow leaves out capitalized software (Procore 355.5 against 285.1).
42. Capital leases in debt for some (BWLD, Sonic) and not others (Red Robin's $8.0M).
43. Convertible notes at carrying value, not face: say so.
44. Statistics include 508x and 195x EV/EBITDA.
45. owners: nan dollar values; an option exercise counted as a purchase.

Flags
46. "no debt line was found" printed for a company with debt (the note is about an older year).
47. Two opposite interest-coverage notes on one company.
48. "an acquisition closed" for a disposal (item 2.01 is either).
49. A material agreement after the latest 10-Q (Bob Evans' $200M sale-leaseback) shown only as a routine 1.01.
50. A dropped company is not named in the workbook.

Finding
51. screen: SIC 7372 returned only names starting 3 to C (the SIC listing is alphabetical and was cut at 400).
52. search "sonic corp" led with Sonic Automotive.
53. pack prints "Lines used for EV" twice.

Instructions
54. SaaS metrics (gross margin, SBC, FCF less SBC, deferred revenue, RPO): where each is.
55. Leases before 2019: "operating lease", "rent"; 53-week: search "53 weeks" and "53-week".
56. Debt / EBITDA: on the multiples sheet, live.
57. Drop the "margins on half the set first" advice (pack on eight took 72 s).

From the third round-two coworker (REITs, banks, utilities, one quick question):
60. Subsidiary co-registrants' shares added to the parent's (Alliant +IPL +WPL; MGE Energy +MGE): market cap 10% and 46% high.
61. margins does not say results were released after the latest 10-Q (multiples does).
62. A filing three years old (United Bancshares, FY2022) priced at today's price with no flag.
63. A US bank's deposits listed as "debt (IFRS financial liabilities)".
64. No EBITDA where the statement has revenue, total operating expenses and D&A but no operating income or pretax line (CubeSmart).
65. Xcel's fiscal-year debt leaves out the current portion (us-gaap LongTermDebt used for the noncurrent line).
66. screen for banks: no total assets, no state filter; revenue meaningless.
67. Banks: no ROA or efficiency ratio; "revenue" and margins printed that mean nothing.
68. filings with no --form lists only 10-Ks.
69. footnotes "FFO" matches "affordable".
70. The pack path names search_company (an MCP tool) in a message.

# Status at 13:45 on 2026-11-28

Fixed, each with a test or an eval question: 1-5, 7, 9-17 (17 partly: headings filtered, quotes still pick some
boilerplate), 18-23, 25-31, 40-42, 44, 46-57, 60-70.

Open, and why:
- 6: `financials` LTM aligns signs where the two filings mark the line differently; where both mark it the same
  and print opposite signs (Xcel's debt repayments) it still adds them. Rare; the footnote says to check.
- 8: Caterpillar's noncontrolling interest of -1 is what its balance sheet shows.
- 24: 8-K item 1.01 is labelled by its item, not its content. One after the latest report is now flagged with its
  accession number; reading every 8-K to label it would cost a request each.
- 43: convertible notes are at carrying value (the balance sheet's), not face. SKILL.md says so.
- 45: a Form 4 "purchase" with no price is now left out of the dollar totals and footnoted, not reclassified.
- Not built: adjusted EBITDA, diluted shares, EBITDAR or lease-adjusted leverage, implied cap rates, NIM, deal
  multiples as an output, a one-time-items table by period. Each needs judgment or data the statements do not
  tag; the instructions say where the inputs are and that the arithmetic is the analyst's.
- Workbook formulas carry no cached values (the library that writes them cannot calculate): a previewer that
  does not recalculate shows blank multiples. The Markdown answer carries the same table.
