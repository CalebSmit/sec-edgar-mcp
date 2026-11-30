# Setting up the SEC EDGAR skill for an organization

For the Claude.ai Owner and whoever maintains the skill. About fifteen minutes.

## 1. Build the zip

```
python build_skill.py --user-agent "Firm Name research-contact@firm.com"
```

The SEC requires every automated request to name who is asking, in the form "Company Name contact@company.com".
One line for the organization is what it asks for, so build the zip with a shared mailbox the firm monitors, not
one person's address: the SEC writes to it if the traffic troubles them. The line goes only into
`dist/sec-edgar.zip`, never into the repository.

A person can use their own address for a chat: when someone tells Claude their work email, Claude runs
`sec.py whoami name@firm.com`, and that chat's requests carry it (with the firm's name from the shared line).
Only addresses at the shared line's domain are accepted; nothing is kept after the chat. There is no list of
staff to maintain, and none is needed: a shared list in Box or a spreadsheet could not be read from the sandbox
without opening more network access, and the sandbox is not told who the user is. The SEC limits requests by
network address, not by email, so individual addresses do not raise the limit.

## 2. Allow the network access it needs

Organization settings > Capabilities > Code execution > network egress. Allow:

| Domain | Why |
|---|---|
| `www.sec.gov`, `data.sec.gov`, `efts.sec.gov` | Filings, company data, full-text search |
| Package managers (PyPI: `pypi.org`, `files.pythonhosted.org`) | Only if the sandbox lacks pandas, numpy, pyarrow or lxml: setup then downloads those. Everything else is in the zip. |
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
- **Nothing is stored between chats.** Each chat installs the packages again, from files inside the zip: a few
  seconds where the sandbox already has pandas, numpy, pyarrow and lxml, and one to two minutes where it has to
  download any of those. `setup` prints which happened ("Ready in 5 s (from the skill's own files, nothing
  downloaded)"). Filings are fetched fresh; within a chat, filings already read are reused.
- **The zip is about 24 MB** because it carries compiled packages for Python 3.11, 3.12 and 3.13. If the upload
  is refused for size, ask Claude to "run the sec-edgar doctor" with any earlier build to see the sandbox's
  Python, then build for that one alone: `python build_skill.py --user-agent "..." --pythons 3.12` (about
  13 MB). `--no-wheels` gives the 120 KB zip that downloads everything in each chat.
- **No client data leaves the chat.** The skill sends only company identifiers and search words to sec.gov
  (and a ticker to Yahoo if that fallback is allowed). It has no account, key or database.
- **Versions are pinned** (`edgartools==6.4.0`), so an upstream release cannot change answers overnight. Test a
  new version with `python eval/run.py` and `eval/sandbox_test.sh` before raising the pin.

## When a user reports a problem

Ask for the doctor's output and the command's output. `lab/fault_test.sh` reproduces each network failure
(blocked domain, SEC throttle, server error, timeout) behind a proxy, to check the message a user would see.
