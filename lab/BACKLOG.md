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
