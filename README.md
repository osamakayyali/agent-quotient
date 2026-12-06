# AQ: Agent Quotient

**How well do you work with AI agents?** AQ reads your Claude Code and Codex history on your own
machine and scores how you work with them, on five axes, with an archetype, your patterns and
growth edges to work on.

> Open source. Runs on your machine; your prompts never leave it.

```
Example
Execution leverage   7.5   ███████▌
Steering             6.0   ██████
Engineering quality  4.5   ████▌
Product thinking     8.0   ████████
Planning             5.0   █████
Archetype: Product Thinker
```

## Run it

Python 3.9 or newer, nothing else to install.

**Claude Code**

```
/plugin marketplace add osamakayyali/agent-quotient
/plugin install aq@agent-quotient
/aq:run
```

**Codex**

```bash
git clone https://github.com/osamakayyali/agent-quotient ~/agent-quotient
mkdir -p ~/.codex/skills && cp -r ~/agent-quotient/codex-skill/aq ~/.codex/skills/
```

Then ask Codex: "what's my AQ?" Codex scores everything in one session, so it looks at up to
20 episodes rather than 60.

Either way, your agent scans your history, tells you how many episodes it found, and asks before
scoring. Scoring takes a few minutes and uses your own plan, about one short run per episode.
When it is done it opens `~/aq-report/report.html`.

Options: `/aq:run --since 60d` for a longer window, `--project NAME` for one project,
`--exclude NAME` to skip one.

## What happens to your data

- AQ reads `~/.claude/projects` and `~/.codex/sessions` on your machine. It never uploads them.
- API keys, tokens, passwords and email addresses are redacted before any text reaches the
  scorer, and the scorer is the agent session you are already using.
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
   - **Execution leverage**: how much you get done through the agent.
   - **Steering**: catching wrong turns and correcting them precisely.
   - **Engineering quality**: tests, verification, care with changes.
   - **Product thinking**: users, scope, trade-offs.
   - **Planning**: thinking before building.
3. Your scores are the average over episodes, weighted by how many prompts each had. A final
   pass picks your archetype, patterns, growth edge and a few prompts worth rethinking.
4. AQ also reads **what actually happened**, from your agents' shell commands and the git log:
   tests and checks run and whether the last one passed, pushes and deploys, reverts and hard
   resets, and how often a test or check ran after the last edit in a turn. These are results,
   not writing style, so they are hard to game. From rubric 0.3 the scorer sees them too, but
   only to confirm or contradict what your prompts show: a test the agent ran is not your
   credit, while shipping past a failing test you saw counts against you.

## What the report shows

`report.html` reads like a short lab report, in light or dark mode, on a laptop or a phone:

1. **Overview**: a diagram with one graduated cylinder per axis, filled to your score, plus your
   archetype.
2. **Your level, axis by axis**: what each axis measures, a 1 to 10 ruler split into levels
   (Starting out, Solid, Strong, Exceptional) with a dot for every piece of work scored and a bar
   for your usual range, what you do today, and what the next level looks like with an example
   prompt to copy.
3. **Compared with others**: where you sit among people who have published their AQ. It stays
   hidden until AQ ships a comparison from at least 20 people on the same rubric, so it is never
   made up.
4. **Practice plan**: two or three things to change, each with a prompt to try, and how to tell
   it worked.
5. **Progress**: from your second run, the change on each axis since last time. Earlier
   `scores.json` files are kept in `~/aq-report/history`.
6. **Evidence**: what actually happened (tests run, work shipped, work thrown away), then every
   piece of work that was scored, coloured by level, whether its last test and check passed, and the reasons.
7. **Field notes**: the fun counts (your peak hour, politeness, longest run), then the methods.

Every report says which rubric version and which model scored it. When the rubric changes, the
version goes up, so results from different versions are not mixed.

## How accurate is it?

AQ is tested like a model, not eyeballed.

- **A blind test set.** Eight test builders with very different styles (a careful architect, a
  ship-it-now hacker, a quality guardian, a product thinker, a hard steerer, a hands-off
  delegator, a night owl and an all-rounder), each with an answer key written before any
  scoring. Scorers never see the key and never know who they are scoring.
- **End to end, every version.** Each rubric version runs through the exact commands the plugin
  uses, then `personas/check.py` scores it against the key. Results are saved per version.
- **Results on rubric 0.3,** scored by Claude Sonnet through the plugin's agent mode:

| Check | Result |
|---|---|
| Archetype right | 8 of 8 |
| Axis scores inside the answer key's band (low 1-3, mid 4-6, high 7-9, ±0.5) | 31 of 40 |
| Average distance from the band's middle, per axis (1 to 10 scale) | 0.8 to 1.5 points |
| People put in the right order on each axis (rank correlation) | 0.87 to 0.94 |
| Engineering quality, ordering | 0.94 |

  Every scoring run of 0.3 so far (four, two models) put 28 to 33 of 40 axes in band, with
  the archetype right in 7 or 8 of 8. The table is the final run.

- **The counting is tested line by line.** Around 290 automated tests, including thousands of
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
