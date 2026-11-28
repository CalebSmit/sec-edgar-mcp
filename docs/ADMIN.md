# Setting up the SEC EDGAR skill for an organization

For the Claude.ai Owner and whoever maintains the skill. About fifteen minutes.

## 1. Build the zip

```
python build_skill.py --user-agent "Firm Name research-contact@firm.com"
```

The SEC requires every automated request to name who is asking. For a skill used by many people, use a shared
mailbox the firm monitors, not one person's address: the SEC writes to it if the traffic troubles them, and it
is the same for every user. The contact line goes only into `dist/sec-edgar.zip`, never into the repository.

## 2. Allow the network access it needs

Organization settings > Capabilities > Code execution > network egress. Allow:

| Domain | Why |
|---|---|
| `www.sec.gov`, `data.sec.gov`, `efts.sec.gov` | Filings, company data, full-text search |
| Package managers (PyPI: `pypi.org`, `files.pythonhosted.org`) | `pip install edgartools openpyxl`, once per chat |
| `query1.finance.yahoo.com` (optional) | The unofficial price fallback when a user gives no prices. Leave it out to force licensed prices: the tool then asks for them. |

## 3. Upload and share

Upload `dist/sec-edgar.zip` as a skill and share it with the organization. To update, build a new zip and replace
it; the version is printed in every answer's Source block ("Tool: sec-edgar 1.1.0") and by the doctor, so you can
tell which build produced an answer someone sends you.

## 4. Check it

In a new chat: "Run the sec-edgar doctor." Every line should pass. Then: "Trading multiples for CAT, DE and AGCO."

## What to expect with many users

- **The SEC allows about ten requests a second per address**, and Claude.ai's sandboxes share addresses. Each
  session holds itself to a few a second and backs off when told to. If many people run large comp sets in the
  same minute, some will see "The SEC is limiting requests": the fix is to wait a minute. A block lasts about
  ten minutes and lifts by itself.
- **Nothing is stored between chats.** Each chat installs the packages again (half a minute to two minutes)
  and fetches filings fresh. Within a chat, filings already read are reused.
- **No client data leaves the chat.** The skill sends only company identifiers and search words to sec.gov
  (and a ticker to Yahoo if that fallback is allowed). It has no account, key or database.
- **Versions are pinned** (`edgartools==6.4.0`), so an upstream release cannot change answers overnight. Test a
  new version with `python eval/run.py` and `eval/sandbox_test.sh` before raising the pin.

## When a user reports a problem

Ask for the doctor's output and the command's output. `lab/fault_test.sh` reproduces each network failure
(blocked domain, SEC throttle, server error, timeout) behind a proxy, to check the message a user would see.
