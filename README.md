# AQ: Agent Quotient

**How well do you work with AI agents?** One command reads your Claude Code and Codex history on
your own machine and scores how you work, on five axes, with the one thing to try next.

```bash
npx agent-quotient
```

<p align="center"><img src="docs/aq-demo.gif" alt="AQ running in a terminal: it finds 42 pieces of work, asks once, scores them with a live progress bar, then shows five score bars and what to try next" width="720"></p>
<p align="center"><sub>Example run on made-up demo history, sped up.</sub></p>

> Open source. Runs on your machine. AQ uploads nothing; scoring goes through your own Claude Code
> or Codex, on your own plan.

## Run it

You need Claude Code or Codex, and Python 3.9 or newer (on a Mac it comes with the Xcode command line tools).

AQ reads your history, says how many pieces of work it found and how long scoring will take, and
asks once before it starts. Your own `claude` (or `codex`) scores each piece in a short headless
run on your plan. When it is done it opens `~/aq-report/report.html`.

Options: `npx agent-quotient --since 60d` for a longer window, `--project NAME` for one project,
`--exclude NAME` to skip one, `--judge codex` to score with Codex.

**Without Node**

```bash
git clone https://github.com/osamakayyali/agent-quotient && python3 agent-quotient/run_aq.py
```

**Or inside Claude Code**

```
/plugin marketplace add osamakayyali/agent-quotient
/plugin install aq@agent-quotient
/aq:run
```

**Or inside Codex**

```bash
git clone https://github.com/osamakayyali/agent-quotient ~/agent-quotient
mkdir -p ~/.codex/skills && cp -r ~/agent-quotient/codex-skill/aq ~/.codex/skills/
```

Then ask Codex: "what's my AQ?" Codex scores everything in one session, so it looks at up to
20 pieces of work rather than 60.

## What happens to your data

- AQ reads `~/.claude/projects` and `~/.codex/sessions` on your machine. It never uploads them.
- API keys, tokens, passwords and email addresses are redacted before any text reaches the
  scorer, and the scorer is your own Claude Code or Codex, on your own plan.
- You get four files in `~/aq-report`:
  - `report.html` quotes your own prompts. **Keep it to yourself.**
  - `scores.json` holds numbers and labels only. Safe to share.
  - `share.svg` is a card with your scores. Safe to share.
  - `aq-badge.svg` is a README badge with your archetype and strongest axis. Safe to share.
- `~/aq-report/work` holds what scoring needs: excerpts of your prompts (keys and passwords
  redacted), session titles and project paths. **Keep it to yourself** and delete it when you
  are done.

## How the scoring works

1. Your sessions are grouped into **episodes**: a burst of commits within two hours, else one
   session (or one pull request, with `--use-gh`). The last 30 days, at most 60 episodes.
2. Each episode is scored 1 to 10 on five axes, using the public rubric in
   [`aq/rubric.md`](aq/rubric.md):
   - **Shipping**: how much you get done through the agent.
   - **Direction**: catching wrong turns and correcting them precisely.
   - **Craft**: tests, verification, care with changes.
   - **User sense**: users, scope, trade-offs.
   - **Foresight**: thinking before building.
3. Your scores are the average over episodes, weighted by how many prompts each had. A final
   pass picks your archetype, patterns, growth edge and a few prompts worth rethinking.
4. AQ also reads **what actually happened**, from your agents' shell commands and the git log:
   tests and checks run and whether the last one passed, pushes and deploys, reverts and hard
   resets, and how often a test or check ran after the last edit in a turn. These are results,
   not writing style, so they are hard to game. From rubric 0.3 the scorer sees them too, but
   only to confirm or contradict what your prompts show: a test the agent ran is not your
   credit, while shipping past a failing test you saw counts against you.

## What the report shows

`report.html` opens on one screen, about 150 words, that answers three questions:

- **Where you are:** your archetype, your five scores with a level for each (Starting out, Solid,
  Strong, Exceptional), and the numbers behind them from your own history.
- **What works:** when one axis is Strong or better, one thing to keep doing, in the scorer's
  words about your own work.
- **What next:** one change for your weakest axis, written as "when X, do Y", a prompt to copy,
  and the score to aim for when you run AQ again in two weeks.

Everything else is one click away, folded under that screen: why each score (with a ruler for
every piece of work), what actually happened (tests, pushes, rework), your habits and prompts
worth rethinking, fun stats, your progress from the second run, how you compare once 20 people
have published on the same rubric, the share kit, and how it was scored. Light or dark, laptop or phone.

Every report says which rubric version and which model scored it. When the rubric changes, the
version goes up, so results from different versions are not mixed.

## How accurate is it?

AQ is tested like a model, not eyeballed.

- **A blind test set.** Eight test builders with very different styles (a careful planner, a
  ship-it-now sprinter, a perfectionist, a user champion, a hands-on director, a hands-off
  conductor, a late-night coder and a generalist), each with an answer key written before any
  scoring. Scorers never see the key and never know who they are scoring.
- **End to end, every version.** Each rubric version runs through the exact commands the plugin
  uses, then `personas/check.py` scores it against the key. Results are saved per version.
- **Results on rubric 0.3,** scored through the plugin's agent mode:

| Check | Result |
|---|---|
| Archetype right | 8 of 8 |
| Axis scores inside the answer key's band (low 1-3, mid 4-6, high 7-9, ±0.5) | 31 of 40 |
| Average distance from the band's middle, per axis (1 to 10 scale) | 0.8 to 1.5 points |
| People put in the right order on each axis (rank correlation) | 0.87 to 0.94 |
| Craft, ordering | 0.94 |

  Every scoring run of 0.3 so far (four, two models) put 28 to 33 of 40 axes in band, with
  the archetype right in 7 or 8 of 8. The table is the final run.

  Rubric 0.4 changes only the report: each suggestion names the axis it lifts and is written as
  a "when X, do Y" line, and a level is read from the score as shown (6.45 shows as 6.5, Strong).
  The axis rules are the same as 0.3, so the table still describes axis accuracy. The 0.4
  end-to-end run has not been done yet.

- **The counting is tested line by line.** Around 320 automated tests, including thousands of
  randomly generated sessions, real Claude Code and Codex transcript formats, secret redaction
  and a check that nothing private reaches `scores.json` or the share card.
- **Results, not style.** Tests run, failures left open, work shipped and work thrown away are
  read from what actually happened, so polite or long prompts do not buy a score.

Every number above comes from [`personas/results/`](personas/results/), with the full per-axis
breakdown for each version. To rerun it yourself:

```bash
python3 personas/scan.py work/personas          # build the 8 test builders and scan each one
```

Then, for each `<id>`, score it exactly as `/aq:run` does, with `W=work/personas/<id>/work`:

```bash
python3 run_aq.py pending --work $W            # the episodes still to score
python3 run_aq.py prompt <episode> --work $W   # give this to a fresh agent; save its JSON answer
python3 run_aq.py submit <episode> --file answer.json --work $W
python3 run_aq.py prompt --profile --work $W   # once every episode is in, the same for the profile
python3 run_aq.py submit --profile --file profile.json --work $W
python3 run_aq.py report --judge agent --yes --work $W --out work/run/<id>
```

Finally `python3 personas/check.py work/run` compares all eight with the answer key, and
`--save` writes the result to `personas/results/`.

## Share your AQ

Every report ends its "At a glance" section with a share kit, built only from your scores and
labels, never your prompts:

- **A card** (`share.svg`, or PNG from the report) with your archetype and five axes, sized for
  X, LinkedIn and Slack.
- **A ready-made post** to copy, with your strongest axis and a link so others can measure theirs.
- **A README badge** (`aq-badge.svg`) for your GitHub profile, linking back here.

```markdown
[![My AQ](aq-badge.svg)](https://github.com/osamakayyali/agent-quotient)
```

## Run it by hand

```bash
git clone https://github.com/osamakayyali/agent-quotient && cd agent-quotient
python3 run_aq.py scan                  # read your history, plan the episodes
python3 run_aq.py judge                 # score them with `claude -p` (or --judge codex)
python3 run_aq.py report --out ~/aq-report
```

`judge` runs the CLI headless from an empty folder: `claude -p` with no tools, no MCP servers and
no saved session; `codex exec` in its read-only sandbox, which can still read files but not
change them. To score inside your own agent instead, use `pending`, `prompt <id>` and
`submit <id> --file answer.json`, which is what the plugin does.

Tests: `python3 -m unittest`.

## Licence

MIT.
