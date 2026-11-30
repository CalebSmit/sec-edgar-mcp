"""Analyst questions the Skill must answer, each with the command that answers it.

`must` holds regexes the output has to contain; a question passes when the command
exits 0, every `must` matches, and nothing in `must_not` does. The companies are
picked because their filings differ: banks and insurers have no cost of goods,
REITs report FFO, retailers have 52/53-week years, foreign filers use 20-F or
40-F and often IFRS, and spin-offs and recent IPOs have short histories.
"""
PRICES = "CAT=561.31:373.73,DE=471.20:410.15"   # placeholders: the test is the arithmetic, not the prices

Q = [
    # find and read
    ("search-small", "Who is Alamo Group?", ["search", "alamo group"], [r"ALG", r"SIC"]),
    ("profile-small", "What does Alamo Group do, and what are its risks?", ["profile", "ALG", "--max-chars", "4000"], [r"Source"]),
    ("profile-20f", "What does SAP do? (20-F)", ["profile", "SAP", "--max-chars", "4000"], [r"Source", r"20-F", r"Item 4\. Information", r"Characters 0 to 2,000 of \d"]),
    ("filings-8k", "Caterpillar's recent 8-Ks", ["filings", "CAT", "--form", "8-K", "--limit", "8"], [r"8-K", r"2\.02|Item"]),
    ("section-7a", "Target's market risk disclosures", ["section", "TGT", "7A", "--max-chars", "3000"], [r"(?i)interest rate|market risk"]),
    ("read-proxy", "Oshkosh's latest proxy statement", ["read", "OSK", "--form", "DEF 14A", "--max-chars", "3000"], [r"DEF 14A", r"Source"]),
    ("read-8k-list", "What is in Caterpillar's latest 8-K?", ["read", "CAT", "--form", "8-K", "--max-chars", "2000"], [r"Source"]),
    ("read-past-10k", "Deere's 10-K from two years ago, MD&A", ["read", "DE", "--which", "2024", "--section", "7", "--max-chars", "3000"], [r"Source", r"2024", r"Characters 0 to 3,000 of \d"]),
    ("footnotes-covenant", "Oshkosh's debt covenants", ["footnotes", "OSK", "covenant", "--max", "4"], [r"(?i)covenant"]),
    ("footnotes-10q", "Deere's restructuring in its latest 10-Q", ["footnotes", "DE", "restructuring", "--form", "10-Q", "--max", "4"], [r"(?i)restructur"]),
    ("fulltext-comps", "Which of CAT and DE mentioned tariffs in 10-Qs this year?", ["fulltext", "tariff", "--tickers", "CAT,DE", "--forms", "10-Q", "--start", "2026-01-01", "--limit", "10"], [r"10-Q"]),

    # statements
    ("fin-software", "Microsoft's statements, five years", ["financials", "MSFT", "--years", "5"], [r"(?i)revenue", r"LTM|YTD"]),
    ("fin-bank", "JPMorgan's statements", ["financials", "JPM"], [r"(?i)interest income|net interest", r"Source"]),
    ("fin-reit", "Realty Income's statements", ["financials", "O"], [r"(?i)rental|revenue", r"Source"]),
    ("fin-insurer", "Travelers' statements", ["financials", "TRV"], [r"(?i)premium", r"Source"]),
    ("fin-retail", "Target's statements (52/53-week year)", ["financials", "TGT"], [r"(?i)sales", r"LTM|YTD"]),
    ("fin-20f", "SAP's statements (20-F, IFRS)", ["financials", "SAP"], [r"(?i)revenue", r"Source", r"EUR millions"]),
    ("fin-40f", "Canadian Natural Resources (40-F)", ["financials", "CNQ"], [r"Source"]),
    ("fin-spinoff", "GE Vernova's statements (2024 spin-off)", ["financials", "GEV"], [r"(?i)revenue|sales", r"Source"]),
    ("segments-cat", "Caterpillar's segments", ["segments", "CAT", "--max-chars", "3000"], [r"(?i)segment"]),
    ("segments-wmt", "Walmart's segments", ["segments", "WMT", "--max-chars", "3000"], [r"(?i)segment|walmart u\.s\."]),

    # notes, facts, history
    ("notes-debt", "Oshkosh's debt note", ["notes", "OSK", "debt"], [r"(?i)debt|credit"]),
    ("notes-list-bank", "What notes does JPMorgan's 10-K have?", ["notes", "JPM"], [r"(?i)note"]),
    ("notes-leases-reit", "Prologis' lease note", ["notes", "PLD", "leases"], [r"(?i)lease", r"Source"]),
    ("facts-rpo", "Caterpillar's backlog (remaining performance obligation)", ["facts", "CAT", "remaining performance obligation"], [r"(?i)performance obligation"]),
    ("facts-buyback", "Microsoft's buybacks", ["facts", "MSFT", "repurchase"], [r"(?i)repurchase"]),
    ("facts-insurer", "Travelers' catastrophe losses", ["facts", "TRV", "catastrophe"], [r"(?i)catastroph"]),
    ("history-rev", "Walmart's revenue over 10 years", ["history", "WMT", "Revenues", "--limit", "10"], [r"\$\d"]),
    ("history-q", "Target's quarterly net income", ["history", "TGT", "NetIncomeLoss", "--quarterly", "--limit", "8"], [r"\$\d"]),
    ("history-ifrs", "SAP's revenue history (IFRS)", ["history", "SAP", "Revenue", "--limit", "8"], [r"\d"]),
    ("history-shares", "Deere's share count history", ["history", "DE", "CommonStockSharesOutstanding", "--limit", "8"], [r"\d"]),

    # comp sets
    ("peers-ind", "Peer table: machinery", ["peers", "CAT", "DE", "CNH", "AGCO", "TEX"], [r"CAT", r"AGCO"]),
    ("peers-bank", "Peer table: banks", ["peers", "JPM", "USB", "PNC"], [r"JPM"]),
    ("peers-retail", "Peer table: retail", ["peers", "WMT", "TGT", "COST"], [r"COST"]),
    ("peers-soft", "Peer table: software", ["peers", "MSFT", "CRM", "ADBE"], [r"ADBE"]),
    ("margins-ind", "Why did machinery EBITDA margins move?", ["margins", "CAT", "DE", "CNH", "AGCO", "TEX", "OSK"], [r"\| AGCO \| LTM", r"\| OSK \| LTM", r"What management says"]),
    ("margins-soft", "Why did software margins move?", ["margins", "MSFT", "CRM", "ADBE", "--no-mdna"], [r"\| MSFT \| LTM", r"\| ADBE \| LTM"]),
    ("margins-retail", "Why did retail margins move? (52/53 weeks)", ["margins", "WMT", "TGT", "COST", "--no-mdna"], [r"\| WMT \| LTM", r"\| COST \| (FY|LTM)", r"\| TGT \| LTM"]),
    ("margins-bank", "Bank margins (EBITDA not meaningful)", ["margins", "JPM", "USB", "--no-mdna"], [r"not meaningful", r"tangible book"]),
    ("margins-reit", "REIT margins", ["margins", "O", "PLD", "--no-mdna"], [r"\| O \|.*\d"]),
    ("margins-new", "Margins for a spin-off and a recent IPO", ["margins", "GEV", "CAVA", "--no-mdna"], [r"\| GEV \|.*\d", r"\| CAVA \|.*\d"]),
    ("margins-20f", "SAP margins (20-F, half-year reporting)", ["margins", "SAP", "--no-mdna"], [r"\| SAP \(EUR\) \|"]),
    ("ev-ind", "Why did Caterpillar's and Deere's EV move?", ["ev", "CAT", "DE", "--prices", PRICES], [r"(?i)share price", r"CAT"]),
    ("ev-20f", "SAP's EV (reports in EUR; prices must be EUR per share)", ["ev", "SAP"], [r"EUR"]),

    # added in the improvement run
    ("mdna-crossref", "Deere's MD&A (its Item 7 points to a caption)", ["segments", "DE", "--max-chars", "3000"], [r"(?i)net sales|net income", r"Characters 0 to 3,000 of [1-9]\d{1,2},"]),
    ("screen-like", "Who else files under Caterpillar's SIC code?", ["screen", "--like", "CAT"], [r"MTW|ASTE", r"Operating margin"]),
    ("screen-sic", "Agricultural machinery over $500M revenue", ["screen", "--sic", "3523", "--min-revenue", "500"], [r"AGCO", r"LNN|ALG"]),
    ("ratios-ind", "Leverage and returns across machinery", ["ratios", "CAT", "DE", "AGCO"], [r"Net debt / EBITDA", r"ROIC"]),
    ("ratios-20f", "SAP ratios (EUR)", ["ratios", "SAP"], [r"EUR", r"EBITDA margin"]),
    ("owners", "Have Oshkosh insiders been buying or selling?", ["owners", "OSK", "--max-filings", "40"], [r"(?i)insider", r"13G"]),
    ("changes-1a", "What is new in Oshkosh's risk factors?", ["changes", "OSK", "1A", "--max", "4"], [r"(?i)\bnew\b", r"(?i)removed"]),
    ("facts-small", "Microsoft buybacks, not a wall of HTML", ["facts", "MSFT", "repurchase", "--limit", "15"], [r"(?i)repurchase"]),
    ("multiples", "The GPC multiples table with medians", ["multiples", "CAT", "DE", "CNH", "AGCO", "OSK", "--prices",
                                                           "CAT=561.31,DE=471.20,CNH=11.20,AGCO=104.50,OSK=128.40"],
     [r"\*\*Median\*\*.*\dx", r"EV / EBITDA"]),
    ("as-of", "Margins as known at a past valuation date", ["margins", "CAT", "OSK", "--no-mdna", "--as-of", "2025-12-31"],
     [r"made public by 2025-12-31", r"\| CAT \| LTM ended 2025-09-30"]),
    ("quarters", "Oshkosh's last eight quarters", ["quarters", "OSK"], [r"Q4 \(derived\)", r"EBITDA margin"]),
    ("quarters-5253", "Deere's quarters (52/53-week year)", ["quarters", "DE"], [r"Q4 \(derived\)"]),
    ("pack", "One workbook for the comp set", ["pack", "CAT", "AGCO", "OSK", "--xlsx", "eval/out/pack.xlsx"], [r"Workbook written"]),

    # 2026-11-28: what the lab day found (random samples, past valuation dates, simulated analysts)
    ("doctor", "Is everything reachable?", ["doctor"], [r"All checks passed"]),
    ("former-filer", "A comp since taken over, by name, at a past date",
     ["multiples", "activision blizzard", "TTWO", "--as-of", "2021-12-31", "--prices", "activision blizzard=66.53,TTWO=177.7"],
     [r"\| ACTIVISION \| LTM 2021-09-30", r"made public by 2021-12-31"]),
    ("typo", "A misspelt company name", ["margins", "caterpiller", "--no-mdna"], [r"\| CAT \| LTM"]),
    ("search-largest", "The largest listed match leads", ["search", "marsh"], [r"MARSH & MCLENNAN"]),
    ("excise", "Brewers on net sales, not sales before excise tax", ["multiples", "TAP", "--as-of", "2019-06-30", "--prices", "TAP=56"],
     [r"10,741\.4"]),
    ("leases-not-debt", "Watsco's lease liabilities are not debt; its CDs are cash",
     ["multiples", "WSO", "--as-of", "2025-12-31", "--prices", "WSO=336.95"], [r"debt 12\.6 = Finance lease", r"Short-term cash investments"]),
    ("brokers", "Brokers' intangibles amortization is in EBITDA", ["margins", "BRO", "AON", "--no-mdna"],
     [r"Depreciation \+ Amortization", r"Amortization and impairment of intangible assets"]),
    ("asset-manager", "T. Rowe is an operating company; Schwab is not", ["margins", "TROW", "SCHW", "--no-mdna"],
     [r"\| TROW \| LTM", r"SCHW: .*balance-sheet financial"]),
    ("notes-da", "D&A that is only in the notes (GSK)", ["margins", "GSK", "--no-mdna"], [r"tagged in the notes", r"\| GSK \(GBP\) \| FY ended"]),
    ("no-op-income", "EBITDA without an operating income line (Thor)", ["margins", "THO", "--no-mdna"],
     [r"\| THO \| (FY|LTM) ended \S+ \| \S+ \| [\d,]+\.\d \| [\d,]+\.\d", r"no operating income line"]),
    ("fin-as-of", "Statements as they stood at a valuation date", ["financials", "TAP", "--years", "2", "--as-of", "2019-06-30"],
     [r"made public by 2019-06-30", r"2019-03-31"], [r"202\d-\d\d-\d\d \((FY|YTD|Q\d)\)"]),
    ("old-8k", "An 8-K from 2019 by its filing date", ["read", "SAM", "--form", "8-K", "--which", "2019-05-09", "--section", "1.01", "--max-chars", "1500"],
     [r"(?i)dogfish"]),
    ("pension-note", "A note whose tables are lost still shows the figures", ["notes", "DE", "pension", "--form", "10-K"], [r"Funded status"]),
    ("ask", "What is driving Oshkosh's access segment?", ["ask", "what is driving demand in the access segment", "OSK", "--limit", "4"],
     [r"(?i)access", r"10-[KQ] filed", r"Passage \d+; \[\d{10}-\d\d-\d{6}\]"]),
    ("ask-years", "How has the tariff story changed over four years?", ["ask", "tariffs", "OSK", "--years", "4"],
     [r"How often it comes up", r"10-K for 20\d\d"]),
    ("ask-comps", "The same question of a comp set", ["ask", "dealer inventory", "CAT", "DE", "AGCO"],
     [r"## CATERPILLAR", r"## DEERE", r"## AGCO"]),
    ("pack-flags", "The pack names the EV lines and the flags",
     ["pack", "CAT", "WSO", "--prices", "CAT=561.31,WSO=340", "--xlsx", "eval/out/pack2.xlsx"],
     [r"Lines used for EV", r"captive finance arm", r"Flags, Read me, Sources", r"Sources \(SEC EDGAR\)"]),
]
