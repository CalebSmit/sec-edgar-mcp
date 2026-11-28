#!/bin/sh
# E2: the same forty long-lived companies at five past valuation dates.  sh lab/as_of_history.sh
T="CAT,DE,HON,EMR,ITW,GWW,PG,KO,HD,NKE,MCD,JNJ,PFE,ABT,MDT,AAPL,MSFT,ORCL,ADP,INTC,XOM,CVX,NUE,DUK,T,VZ,UNP,UPS,WMT,TGT,COST,GIS,CMI,PCAR,OSK,AGCO,TEX,ROK,DOV,SWK"
for d in 2012-06-30 2015-12-31 2018-12-31 2020-12-31 2022-12-31; do
  SEC_RATE_LIMIT_PER_SEC=3 .venv/Scripts/python.exe lab/random_sample.py --tickers "$T" --as-of $d --out e2_$d.jsonl
done
