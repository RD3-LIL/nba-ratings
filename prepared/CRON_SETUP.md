# NBA Ratings automation setup sheet (done Dec 21, 2026)

Status: live since Dec 21, 2026. Repo RD3-LIL/nba-ratings is
public, the site is at https://rd3-lil.github.io/nba-ratings/ ,
Ron pasted the 3 workflow files, added the 2 secrets himself,
extended the ronpom-cron token to both repos, and created all 7
cron-job.org jobs. First daily run landed Dec 21, 2026. This
sheet stays as the record of how it was set up and how to redo
it. No real token or key values are in this file, ever:
placeholders only, Ron enters the real values himself.

What Phase 5 turns on, mirroring RonPom: daily update 6:30 AM,
betting grabs 6:00 AM / noon / 3:00 PM / 5:30 PM / 7:30 PM,
market lines noon / 5:30 PM, all America/Chicago, triggered by
cron-job.org calling the GitHub workflow_dispatch API. The
workflow files have no GitHub schedule blocks on purpose:
cron-job.org is the sole scheduler (RonPom lesson, GitHub cron
duplicated and delayed runs).

Playbook budget guard: splits ride only 3 of the 5 betting
grabs (6:00 AM, noon, 5:30 PM). The 3:00 PM and 7:30 PM grabs
are PropLine-only. NBA splits: 90/month. RonPom college: about
150/month. Combined about 300 of Playbook's 500/month free
limit. PropLine: 5/day of 1,000/day.

Code first: Muse pushes the new builder/collector code and seed
data to the repo before any workflow is test-run. Actions runs
the code in the repo, so without that push it would rebuild the
old Nov 27 site. After the code push, the first Daily update run
commits the whole rebuilt site in one git commit. That replaces
pushing 573 generated files in 17 batched approval taps.
Automation commits use the proper github-actions[bot] identity,
so Pulse will not show invalid-email-address like RonPom.

## Ron's hand steps, in order

1. Flip the repo public: github.com/RD3-LIL/nba-ratings >
   Settings > General > Danger Zone > Change visibility >
   Make public. Then Settings > Pages: Source "Deploy from a
   branch", Branch "main", folder "/ (root)", Save. Site will
   be https://rd3-lil.github.io/nba-ratings/ once a build lands
   on main.
2. Paste the 3 workflow files. For each file in prepared/
   (daily-update.yml, betting-data.yml, market-lines.yml):
   repo > Add file > Create new file, path
   `.github/workflows/<same filename>`, paste the whole file,
   Commit directly to main. Muse cannot push .github/ paths
   (connector returns 403), this step is Ron's hands only.
3. Add the 2 secrets himself: repo > Settings > Secrets and
   variables > Actions > New repository secret, twice:
   - Name: `PLAYBOOK_API_KEY`, value: same key as RonPom
   - Name: `PROPLINE_API_KEY`, value: same key as RonPom
   Muse cannot copy secrets between repos and never sees them.
4. Cron token: either extend the existing ronpom-cron
   fine-grained token's repository access to include
   RD3-LIL/nba-ratings (GitHub > Settings > Developer settings
   > Personal access tokens > Fine-grained tokens > ronpom-cron
   > Repository access > add nba-ratings; Actions read/write
   permission already set), or make a second token the same way
   scoped to nba-ratings only. Note the expiry date either way.
5. Create the 7 cron-job.org jobs below, field by field.
6. Tell Muse steps 1 to 5 are done. Muse pushes the new code,
   verifies the workflow files match prepared/ exactly, and
   confirms the repo is public. Do not test-run before that.
7. Test run one: cron-job.org "Test run" on the NBA daily job,
   or Actions tab > Daily update > Run workflow. First run
   bootstraps the full season from ESPN, about 8 minutes, then
   commits the rebuilt site in one commit. Success from
   cron-job.org is HTTP 204. 401 means bad token, 404 usually
   means workflow filename or token repo access, 422 means the
   body is wrong.
8. Tell Muse it ran. Muse verifies: Actions run green,
   commit landed, Pages shows the new build with data-through
   date, betting grabs landing, then watches the first full day
   of slots (trigger, build, commit, live page are separate
   stages and get reported separately).

## Cron jobs, copyable field by field

Same for every job except name, URL, schedule, and body:

- Request method: `POST`
- Timezone: `America/Chicago`
- Header 1 name: `Authorization`
- Header 1 value: `Bearer <YOUR TOKEN>`
- Header 2 name: `Accept`
- Header 2 value: `application/vnd.github+json`
- Header 3 name: `X-GitHub-Api-Version`
- Header 3 value: `2022-11-28`
- Header 4 name: `Content-Type`
- Header 4 value: `application/json`

Seven jobs, not three: a cron-job.org custom schedule is hours
crossed with minutes, so one betting job cannot express
6:00/noon/3:00/5:30/7:30 without also firing at 6:30, 12:30
and other unwanted times, and the splits vs PropLine-only split
needs different request bodies anyway.

### Job 1: NBA daily update

- Name: `NBA daily update`
- URL: `https://api.github.com/repos/RD3-LIL/nba-ratings/actions/workflows/daily-update.yml/dispatches`
- Schedule: every day, hour `6`, minute `30` (6:30 AM Chicago)
- Body: `{"ref":"main"}`

### Job 2: NBA betting with splits, on hour

- Name: `NBA betting splits on hour`
- URL: `https://api.github.com/repos/RD3-LIL/nba-ratings/actions/workflows/betting-data.yml/dispatches`
- Schedule: every day, hours `6,12`, minute `0` (6:00 AM, noon)
- Body: `{"ref":"main","inputs":{"include_splits":"true"}}`

### Job 3: NBA betting with splits, evening

- Name: `NBA betting splits evening`
- URL: `https://api.github.com/repos/RD3-LIL/nba-ratings/actions/workflows/betting-data.yml/dispatches`
- Schedule: every day, hour `17`, minute `30` (5:30 PM)
- Body: `{"ref":"main","inputs":{"include_splits":"true"}}`

### Job 4: NBA betting PropLine only, afternoon

- Name: `NBA betting propline afternoon`
- URL: `https://api.github.com/repos/RD3-LIL/nba-ratings/actions/workflows/betting-data.yml/dispatches`
- Schedule: every day, hour `15`, minute `0` (3:00 PM)
- Body: `{"ref":"main","inputs":{"include_splits":"false"}}`

### Job 5: NBA betting PropLine only, evening

- Name: `NBA betting propline evening`
- URL: `https://api.github.com/repos/RD3-LIL/nba-ratings/actions/workflows/betting-data.yml/dispatches`
- Schedule: every day, hour `19`, minute `30` (7:30 PM)
- Body: `{"ref":"main","inputs":{"include_splits":"false"}}`

### Job 6: NBA market noon

- Name: `NBA market noon`
- URL: `https://api.github.com/repos/RD3-LIL/nba-ratings/actions/workflows/market-lines.yml/dispatches`
- Schedule: every day, hour `12`, minute `0` (noon)
- Body: `{"ref":"main"}`

### Job 7: NBA market evening

- Name: `NBA market evening`
- URL: `https://api.github.com/repos/RD3-LIL/nba-ratings/actions/workflows/market-lines.yml/dispatches`
- Schedule: every day, hour `17`, minute `30` (5:30 PM)
- Body: `{"ref":"main"}`

Notes: the 6:00 AM betting grab runs before the 6:30 AM daily
update, keep that gap. Noon and 5:30 PM betting and market jobs
fire at the same minute on purpose; the shared nba-push
concurrency group queues them and the second usually no-ops.
If runs stop months from now, check token expiry first.
