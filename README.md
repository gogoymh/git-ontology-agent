<div align="center">

<img alt="Git Ontology Agent: every request is a branch, every answer is a merge." src="docs/assets/banner.png" width="100%">

<h3 align="center"><a href="https://goyodrive.com/product/preconquer/"><img src="https://raw.githubusercontent.com/preconquer/preconquer/main/assets/icon.png" width="44" align="absmiddle" alt="Preconquer helm"></a>&ensp; Built with <a href="https://goyodrive.com/product/preconquer/">Preconquer</a></h3>

<p>
  <a href="https://github.com/gogoymh/git-ontology-agent/stargazers"><img src="https://img.shields.io/github/stars/gogoymh/git-ontology-agent?style=social" alt="GitHub stars"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue" alt="License: MIT"></a>
  <img src="https://img.shields.io/badge/python-3.9%2B-3776AB?logo=python&logoColor=white" alt="Python 3.9+">
  <img src="https://img.shields.io/badge/dependencies-0-brightgreen" alt="Zero dependencies">
</p>

<p>
  <a href="#what-it-is">What it is</a> ·
  <a href="#timeline">Timeline</a> ·
  <a href="#what-the-ontology-does">Ontology</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="#examples">Examples</a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="#terminal-ui">Terminal UI</a> ·
  <a href="#mcp">MCP</a> ·
  <a href="#providers">Connect a model</a> ·
  <a href="docs/goa-intro-ko.pptx">소개 자료(한국어)</a>
</p>

</div>

**Why use Git and an ontology for an agent?**

Git lets the agent keep working on one branch while it handles a separate request on another. The ontology tracks dependencies so a follow-up only reopens the work it affects. When the branches merge, it tells the agent which results to keep.

## What it is

- 💬 **Interim answers.** Get a reply from the latest commit, or a separate answer as soon as that task finishes.
- ✅ **Final answer.** Get the completed result after the work merges into `main`.
- 🧾 **Provenance.** Trace each result back to the request that produced it.

**An example.** You ask for a trip plan, add a budget while it works, then ask something unrelated.

| | | |
| --- | --- | --- |
| **R1** | "Plan my Busan business trip next week" | `req/1` starts: checks the KTX timetable, commits 3 hotel candidates |
| ↳ | *Started* | "Busan trip plan: checking KTX timetable first." (instant, before any LLM call) |
| **R2** | "Oh, keep the budget under ₩500,000" | judged **k1 supplement** → commits `constraint.budget` to `req/1` and redoes only the hotel step |
| ↳ | *Interim ①* | "KTX is set for Tuesday morning. Applying your ₩500,000 budget, I'm picking the hotel again." |
| **R3** | "By the way, what time is tomorrow's meeting?" | judged **k3 independent** → a separate `req/3` from `main`, merged when done; `req/1` keeps going |
| ↳ | *Started* | "Checking “tomorrow's meeting” separately (tomorrow's calendar first); keeping “Busan trip plan” running." |
| ↳ | *Interim ②* | "Tomorrow's meeting is at 2 PM. Still working on the trip plan." |
| | `req/1` | re-picks the hotel → settles the plan → merges into `main` |
| ↳ | **Final** | "Here is your plan: Tue 08:00 KTX → Hotel A (2 nights, ₩180,000) → … total ₩460,000, within budget. The budget came from your second request." |

| Term | Meaning |
| --- | --- |
| `main` | The conversation state already confirmed to the user |
| Request branch | One branch per request: `req/<n>` |
| Base | The `main` commit a request branch started from: what that request knew when it began |
| Claim | One fact of the work state, such as `trip.city` or `constraint.budget` |
| Relation | How a new request relates to the one in progress, judged by a decision model: supplement, correction, independent, cancel or progress |

## Timeline

The example above, drawn as branches.

```mermaid
gitGraph
  commit id: "C0"
  branch req/1
  commit id: "R1 · KTX timetable"
  commit id: "3 hotel candidates"
  commit id: "R2 · + budget ₩500k (k1)" type: HIGHLIGHT
  checkout main
  branch req/3
  commit id: "R3 · meeting at 2 PM (k3)"
  checkout main
  merge req/3 id: "interim ②"
  checkout req/1
  commit id: "hotel re-picked"
  commit id: "plan settled"
  checkout main
  merge req/1 id: "M · final"
```

- **Interim ①.** When R2 arrives, the LLM writes the interim answer from what `req/1` holds *at that moment*: the KTX that is settled, the budget just added, the hotel being re-picked. The 3 hotel candidates the budget invalidated are left out.
- **Interim ②.** R3 has nothing to do with R1, so it runs on its own `req/3` from `main`. When it is done, `req/3` is merged and its result becomes the interim answer.
- **Final.** Once `req/1` is merged too, the LLM writes the final answer from merge commit `M`. The claims changed from base `C0` to `M` (the plan, the budget applied, and which request each came from) are its material.

## What the ontology does

The work state is not prose. It is a list of typed **claims**, each tagged with the request it came from (`from`), what it depends on (`depends_on`) and where it stands (`status`).

| Claim type | Meaning | Example |
| --- | --- | --- |
| Request | the user's message and its number | `req.2` "keep the budget under ₩500,000" |
| Constraint | a condition to keep | `constraint.budget` = ₩500,000 |
| Assumption | a premise of the work | `trip.city` = Busan |
| Finding | a fact that was checked | `hotel.candidates` = 3 hotels |
| Decision | a chosen result | `plan.hotel` = Hotel A |
| Progress | step-by-step status | `step.hotel` = re-picking |

```yaml
# state.yaml on req/1, right after R2
- {"id": "trip.city", "type": "Assumption", "value": "Busan", "from": "req.1", "status": "confirmed"}
- {"id": "constraint.budget", "type": "Constraint", "value": "₩500,000", "from": "req.2", "status": "confirmed"}
- {"id": "plan.train", "type": "Decision", "value": "Tue 08:00 KTX", "from": "req.1", "status": "confirmed", "depends_on": ["trip.city"]}
- {"id": "hotel.candidates", "type": "Finding", "value": "3 hotels", "from": "req.1", "status": "invalid", "depends_on": ["trip.city", "constraint.*"]}
- {"id": "plan.hotel", "type": "Decision", "from": "req.1", "status": "in_progress", "depends_on": ["hotel.candidates", "constraint.*"]}
```

### ① What to redo: the dependency graph

When a request changes a claim, only the claims that depend on it are redone, following the arrows. Nothing starts over.

```mermaid
flowchart LR
  subgraph S["Supplement · add a ₩500k budget"]
    direction LR
    a1["trip.city<br>Busan"]:::keep --> a3["plan.train<br>kept"]:::keep
    a1 --> a4["hotel.candidates<br>redo"]:::redo
    a2["constraint.budget<br>new"]:::changed --> a4
    a4 --> a5["plan.hotel<br>redo"]:::redo --> a6["plan.total<br>redo"]:::redo
    a3 --> a6
  end
  subgraph C["Correction · Busan → Daegu"]
    direction LR
    b1["trip.city<br>Daegu"]:::changed --> b3["plan.train<br>redo"]:::redo
    b1 --> b4["hotel.candidates<br>redo"]:::redo
    b2["constraint.budget<br>kept"]:::keep --> b4
    b4 --> b5["plan.hotel<br>redo"]:::redo --> b6["plan.total<br>redo"]:::redo
    b3 --> b6
  end
  classDef changed fill:#ede9fe,stroke:#7c5cff,color:#1d1d1f
  classDef redo fill:#fff4e5,stroke:#f59e0b,color:#1d1d1f
  classDef keep fill:#f5f5f7,stroke:#c7c7cc,color:#1d1d1f
```

<sub>Violet: changed by the request · amber: redone · grey: kept · arrows: `depends_on`</sub>

- **Supplement (budget).** Only the hotel candidates, the hotel and the total depend on the budget. The KTX does not, so it stays, and the interim answer can say "KTX is set".
- **Correction (Daegu).** Everything that depends on the city is redone. The budget does not depend on the city, so it is kept.
- **Asked again.** A request you repeat after it was answered does its own work: the result the earlier request left on `main` is marked `invalid` when the new branch opens, then redone.

### ② How to merge: rules by type

Git only says "both sides changed this line". The ontology knows how each type combines, so most conflicts settle by rule.

| Type | Rule | Example |
| --- | --- | --- |
| Constraint | stack: every condition holds | budget ₩500k **and** a morning departure |
| Assumption | one value; the correction wins | Busan → Daegu |
| Decision | recompute before merging if a dependency changed | Hotel A → re-pick |
| Finding | the later check wins | seats available → sold out |
| Progress | never merged; branch-local | "picking a hotel" |
| Request | keep all | req.1, req.2, req.3 |

### ③ How to say it: wording by status

The LLM picks its wording from each claim's `status`, so an interim answer never states unsettled work as fact.

| Status | In the answer | Example |
| --- | --- | --- |
| `confirmed` | said plainly | "KTX is set for Tuesday morning" |
| `in_progress` | said as ongoing | "I'm picking the hotel again" |
| `invalid` | never said | (the 3 old hotel candidates) |
| `superseded` | what changed, and which request changed it | "the city changed to Daegu in your second request" |

### ④ Without an ontology

| Situation | git alone | git + ontology |
| --- | --- | --- |
| A budget is added | doesn't know what to redo: redoes everything, or guesses | redoes only the hotel candidates, hotel and total |
| The city is corrected | Busan results linger and mix with Daegu results | marks everything that depends on the city invalid |
| Merge conflict | line-level text conflict with no meaning | settled by type rules; only the rest is judged |
| Interim answer | can't tell settled from in progress | the status says which is which |
| Final answer | can't say which request each part came from | `from` says exactly |
| Relation judgment | reads the message text only | the claim type a message touches is a clue too (Constraint → likely supplement, Assumption → likely correction) |

## How it works

Every message goes through the same six steps.

| # | Step | Engine | What happens |
| --- | --- | --- | --- |
| 1 | Open request? | git | No `req/*` branch open → a cancel or a progress check is told nothing is in progress; anything else branches from `main`, go to 4 |
| 2 | Relation | decision model | supplement, correction, independent, cancel or progress ([below](#relation-judgment)) |
| 3 | Interim answer | LLM | written from what the branch holds at this moment, plus the judgment; for an independent request, from its result |
| 4 | Process | LLM + ontology | one claim commit per step, any working style (ReAct or other); only dependents of a change are redone (①) |
| 5 | Merge | git + decision model | claim-level merge into `main`; type rules first (②), anything left is asked in the final answer |
| 6 | Final answer | LLM | once every open request is merged, written from what changed between the base and the merge commit |

## Relation judgment

How does a new message relate to the request in progress? One typed `choice` decides.

| Key | Relation | Example (R1: Busan trip) | In git | Answer |
| --- | --- | --- | --- | --- |
| `k1` | supplement | "keep it under ₩500,000" | commit a Constraint to the open branch; redo only the affected steps | interim, then reflected in the final |
| `k2` | correction | "not Busan, Daegu" | retract the old claim, commit the new one, mark its dependents invalid and redo them | interim, then reflected in the final |
| `k3` | independent | "what time is the meeting?" | a new branch from `main`, run in parallel, merged when done | answered right away as an interim |
| `k4` | cancel | "stop, it's off" | close the branch unmerged; its history is kept | interim (confirms the stop) |
| `k5` | progress | "how far along?" | change nothing | interim (current state) |

```jsonc
// what the agent sends the decision model (Typesafe Jev)
{ "model": "typesafe/jev-1.14",
  "state": { "in_progress": "R1: Plan my Busan business trip (current claims ...)",
             "new": "Oh, keep the budget under 500,000 won" },
  "questions": { "relation": { "type": "choice",
      "instructions": "How does the new request relate to the request in progress?",
      "criteria": { "k1": "It adds a condition or information to the work in progress",
                    "k2": "It changes a premise of the work in progress",
                    "k3": "It is a separate request unrelated to the work in progress",
                    "k4": "It asks to stop the work in progress",
                    "k5": "It asks how far the work has progressed" } } } }
```

- Keys are neutral (`k1`, not `supplement`) and the meaning lives only in the definitions, because decision models have been reported to follow option names over their definitions.
- If `relation.confidence` is below `0.8`, the agent asks briefly instead: *"Should I apply this to the trip plan in progress, or handle it separately?"*
- With several requests open, a second `choice` picks which one the message is about.

## Answer rules

Interim answers look at the branch. Final answers look at the merge.

| | Interim answer | Final answer |
| --- | --- | --- |
| When | right when a new message arrives (a new request gets an instant "started"); for an independent request, again when it is done | after every open request branch is merged |
| Source | the latest commit of the branch in progress (not yet merged) | the merge commit: the claims changed from the base to the merge |
| Content | what is settled, how the new message is applied, what is left | the full answer to the first request, noting what later requests changed |
| Tone | says clearly that work is in progress; never states what may still change as settled | if a conflict is left, shows both values and asks |
| Independent request | its answer *is* the interim answer | not repeated, unless it changed the final result |

## Merging and conflicts

A three-way merge, claim by claim, between the base, `main` and the request branch.

1. A claim changed on one side only, or to the same value on both sides, is taken as is.
2. A claim changed differently on both sides is settled by the type rules (②).
3. Only one case has no rule: two independent requests change the same Assumption or Decision differently. A `noul` then asks *"does the later request change the intent of the earlier one?"* At `≥ 0.7` the later value wins; otherwise both are kept and the final answer asks you.
4. Your reply settles it. A neutral `choice` (`k1` neither, `k2` the earlier value, `k3` the later one) reads the reply, whether it names a value, a mark in it or its place ("Daegu", "B로 가자", "2번으로", "the second one"); at `≥ 0.8` the picked value is confirmed on a new `req/<n>` branch (`Chooses: trip.city`), only the claims built on it are marked `invalid` and redone, and the branch merges into `main`. Below that it asks again; a reply that picks neither is a new request.

A branch is not merged while any of its claims is still `invalid` (it waits for the redo), and a cancelled branch is never merged. Thresholds live in `policy.yaml`, versioned in the same repository.

### Edits to your files

With a model connected, the same rules reach the files it edits. Each request works in a folder of its own, and what it changed goes into yours as one commit, or as nothing at all.

| When | What happens |
| --- | --- |
| You are in the middle of a merge, rebase, cherry-pick or revert | It is left alone. The edit is kept, and "apply it" puts it in once you are done |
| You moved to another branch, or dropped the commit it started from | Nothing goes into that branch, and the dropped commit stays dropped |
| You have uncommitted edits | The model sees them, its lines land beside yours, and yours are not committed |
| Both of you changed the same lines | Your file stays as it is. The answer shows both versions, and "apply it" or "discard it" settles it |
| A commit hook refuses it, or it holds a secret key | It is kept, and the answer says why, with the file and line but not the key |
| You say "show me before you apply it" | You get the diff first |
| You say "undo", "undo the second request" or "put a.txt back" | One reverting commit; your later edits stay. It can be applied again |
| You ask "which files did you change?" or "why did a.txt change?" | Answered from the claims and Git, with no model call |

GOA never runs `git merge`, `reset`, `checkout` or `stash` in your folder. It builds the result elsewhere, writes the changed files, and moves the branch only if it is still where it was; if the process dies in between, the next start finishes the job or takes it back. Edits that were kept or cancelled live under `refs/goa/`, out of `git branch`, and outlast a new conversation.

A folder without Git works the same way. Its versions live in `.goa`, and no `.git` appears in your folder. Above 3,000 files or 64 MB there is no snapshot, and GOA says once that it cannot undo there. `GOA_WORKTREE=0` turns all of this off and lets the model edit your folder directly.

## Commit convention

Each commit records what changed, because of which request, and by what judgment. Commits are made with git plumbing only (no checkout, no working tree), so they are safe alongside other work. Older versions of the state are packed as deltas: a conversation of 200 corrections takes under 3 MB, every commit still reads with `git show`, and `git fsck --strict` passes.

```text
constraint.budget: add (₩500,000)

Request: req.2
Relation: k1 supplement (confidence 0.94)
Branch: req/1
Base: 8948a40
Invalidates: hotel.candidates
Decision-Model: typesafe/jev-1.14
```

Answers are commits too, on the `answers` branch. `Answer: interim` records which branch commit an interim answer was written from; `Answer: final` records which merge commit. So "why did it say that back then?" can be replayed exactly: `git show <sha>:state.yaml`.

## Examples

Real output of `goa demo` (offline, no API key). The same trip request, with the relations the first example didn't cover.

**Correction: the premise changes** · `goa demo --scenario correction --lang en`

```text
User (R1)          Plan my Busan business trip next week
  Agent (interim)  Busan trip plan: checking KTX timetable first.
                   ↳ from req/1@3d2aaef

User (R2)          Actually, not Busan but Daegu
  Agent (interim)  Changed the trip city to Daegu. Dropping the KTX and hotel candidates found for Busan and redoing them for Daegu.
                   ↳ from req/1@0502e86 k2 correction
  Agent (final)    Here is your plan: Tue 08:30 KTX (Seoul→Dongdaegu) → Hotel B (2 nights, ₩160,000) → total ₩390,000. The trip city was changed to Daegu in your second request.
                   ↳ from main@7cf5561
```

**Progress and cancel** · `goa demo --scenario cancel --lang en`

```text
User (R1)          Plan my Busan business trip next week
  Agent (interim)  Busan trip plan: checking KTX timetable first.
                   ↳ from req/1@3f1215b

User (R2)          How far along are you?
  Agent (interim)  KTX is set: Tue 08:00 KTX (Seoul→Busan). Found hotel candidates: Hotel C, Hotel B, Hotel A. Now working on the hotel and total.
                   ↳ from req/1@323b99a k5 progress

User (R3)          The trip got cancelled, you can stop
  Agent (interim)  Stopped the Busan trip plan. What I found so far (KTX and hotel candidates) stays in history only.
                   ↳ from cancelled/req/1@3a39837 k4 cancel
```

With nothing left to merge, there is no final answer: the second interim is the last word, and `cancelled/req/1` keeps what was found.

**Ask and adjust** · any [declarative skill](#declarative-skills), offline, after `Quote: 20 units at 15,000 won each`

| You say | What happens |
| --- | --- |
| "What if the quantity were 30?" | the results with 30 next to the ones now; nothing is stored |
| "Can you set the quantity to 30?", "Oops, wrong quantity. It's 30", "Redo it with a quantity of 30" | the same correction as "change the quantity to 30", in English and in Korean, on finished and running work |
| "What quantity gives a total of 3,300,000?", "Compare the total for a quantity of 10 and 20" | answered with the result you named; nothing is stored |
| "How does the total depend on the quantity?" | a row for each of five quantities around the current one |
| "What did you assume?" | the values you gave, each with its request, and the defaults |
| "What matters most?", "Who set the VAT?", "Remind me of the total" | one short answer from the stored claims |
| "What if the unit price goes up 10%?", "What if the quantity doubled?" | the ratio worked out on the value there is: ₩363,000 |
| "What if the quantity were 30?", then "OK, go with that" | the value on offer becomes one ordinary correction, from the request that accepts it; if the work changed in between, it asks first |
| "What if the quantity were 30?", "and with a 10% discount on top?", then "do both" | the second stands on the first: ₩445,500; both values go in as one correction |
| "What if the rent is 600,000 won?" | a quote has no rent: it names the word, works nothing out, and there is nothing to accept afterwards; with a model connected, the model takes it |
| "Compare 10, 20 and 30 units", then "The third one" | sets 30 |
| "Compare 10 and 20 units", "What is the total for 10, 20 and 30 units?" | each value with its result: ₩165,000, ₩330,000, ₩495,000 |
| "Our competitor charges 12,000 won", "Should I raise the price to 18,000 won?" | noted as hearsay, or answered as a what-if; no value changes until you say so |
| "How many units keep the total under 1,000,000 won?" | 60: a bounded search over one input, with the next value that breaks the limit |
| "Why is the grand total 330,000?" | every value it is built on, with the request or default each came from |
| "Raise the unit price by 10%", "double the quantity" | changes the value there is; for an input that is itself a percentage, asks whether you mean a ratio or points |
| "Undo that", "Redo that", "Reset to the first values" | a new correction commit restores the values; history stays |
| "Put only the unit price back to its first value", "Undo the last 2 corrections" | one value, or that many corrections, in one new commit that names what it takes back |
| "Go back to before I added the discount", "Undo only the quantity change" | that point, or that one change, in a new correction commit; a change that was overwritten later is left alone, and it says so |
| "What was the total before the discount?" | read from the commit of that point, with the request it belongs to; nothing changes |
| "Keep the total under 400,000", then "Change the quantity to 30" | held back, with the highest quantity that fits (24); "Change it anyway" goes ahead |
| "What unit price makes the grand total exactly 440,000?" | 20,000, or the nearest value and what it gives |
| "Save this as plan A", "Compare plan A and plan B", "Go back to plan A" | plans are commits: compared side by side, restored as a correction |
| Any of these before the work is done | the same answer and the same end state as afterwards; a result that is not committed yet is computed in memory and said to be unfinished, and nothing is stored |
| A quote, a list of expenses, "Add the quote total to the expenses" while both run | the quote merges first, its total flows into the list, and a later change of the quote recomputes only what leans on it; if the quote is stopped, the list ends without the link and says why |
| "Show me the quote", "Prepare the quote for the client" when there is one | the quote there is; a second one begins only when you ask for a new one |
| "Don't change the quantity", "Keep the quantity as it is and set the unit price to 20,000" | what you rule out stays; only the rest changes |
| "Set the discount to 30,000 won", "make it 30" | a number that fits no input, or could mean several, is asked about; a known unit such as 240 months on a loan in years is converted |
| "New quote: 10 units at 15,000 won", then "Change the first quote's quantity to 30" | both quotes stay on `main`; only the first is worked out again |
| "Add up all quote totals", "Add the first quote total, the second quote total, and expenses total" | up to 20 saved results, each with its work name, original value and unit |
| "Add travel time minutes in all and meeting cost hours" | compatible units are converted to the first result's unit for the calculation. Mixed currencies and unknown units require clarification before a sum, difference or link can use them |
| "profit = grand total - 200000" | your own formula becomes a claim, recomputed when the quote changes |
| "bonus = if(sales > 1000, sales * 10%, 0), sales 1500" | `max` `min` `round` `ceil` `floor` `abs` `sqrt` `if` `^`, parsed (never run as code), with limits on size and depth |
| "Show the formula for the grand total" | net amount + tax amount = 300,000 + 30,000 = 330,000 |
| "What is the median of 3, 7, 9 and 12?", "What date is 100 days from today?" | worked out at once; a date says which day it counts from |
| "Split 1,000,000 in a ratio of 3:2", "How many hours from 9 am to 6 pm?", "What is the probability of rolling a sum of 7 with two dice?" | 600,000 and 400,000; 9 hours; 1/6 (16.67%) |
| "What is 15% of 80,000?", "What is 10% of the grand total?" | answered on the spot; nothing is stored |
| "What is 15% of 1000000?", then "minus 30000?", then "divide that by 4" | 120,000, then 30,000: a sum goes on from the exact value of the last answer; "and 20%?" asks the same question again |
| "Plan A is 50000 won a month plus 100000 to join, plan B is 70000 won a month with no fee. Which is cheaper over a year?" | Plan A, by 140,000 won |
| "Show that as a table", "Export it as CSV", "Export as JSON", "Show a table of the total for 10, 20 and 30 units" | every value with where it came from, or one row per value tried |
| "Which input affects the total the most?" | each input raised by 10% in turn, ranked by how far the total moves |
| "What can you do?" | the work it knows, and how to ask |
| "What was the original quantity?", "What changed?" | read from the commits |
| "Answer in Korean" | the rest of this conversation is in Korean; every number stays |
| "The door code is 4417", then "What is the door code?" | kept as a claim of this conversation, with the request it came from |
| Two jobs in one message | each runs on its own branch with its own values |
| "Make a quote for 20 units at 15000 won each and a payslip with base pay 3000000" | two branches, two results: 330,000 and 2,910,000 |
| "If the quantity is 100 or more, give a 10% discount", then "Change the quantity to 100" | the rule is a claim: 10% off at 100, back to none below it; "What if the quantity were 100?" follows it too |
| "Round the unit price to the nearest 1,000", "How many units do I need for the total to be at least 500,000?" | stored rounded; 31, with what 30 would give |
| "Delete the quote", then "Undo that" | the work leaves `main` and comes back; its commits stay |
| "Quote for Acme: 10 units at 10,000 won each", then "What is the total of the Acme quote?" | a piece of work is called by the name you gave it |
| A pasted mail: "> Change the quantity to 50" | pasted text is no order: it says what the mail asks for and waits for "Apply it" |
| "We might change the quantity to 30 later", "My payroll was late this month" | no value is stored and no work is made up for something only mentioned |
| "BMI 92 kg 188 cm", "Travel time: 150 miles at 60 mph" | values are read by their unit; a number no input clearly takes is asked about, and nothing is confirmed on a default in its place |
| "Change the quantity to 12, the price to 20,000, and tell me the total" | both changes in one correction commit, then the total |
| "Change the quantity to 30 and tell me whether the total is over 500,000 won" | the quantity changes, the 500,000 is not stored, and the answer uses the new total: no, 495,000 |
| "Change the quantity to 30, and if the total is over 400,000 won give a 10% discount" | judged once, on the new total: ₩445,500 |
| "20% off 5 of the 20 units", "Add an installation fee of 50,000 won" | only those 5 are discounted: ₩313,500; the fee is added without VAT, and it says so |
| "Should I maybe raise the price to 20,000? not sure" | shown as a what-if; a doubt changes nothing |
| "Split it between 5 people", "What if I pay it over 4 months?", "How much more is it if I order 12?" | worked out from the stored total; nothing is stored |
| "Run it again without VAT", "recalculate at 18,000 won" | the change is made; the request to show the result is never read as an item or a value |
| "Double check that" | everything is worked out again from its inputs, with each formula |
| "Change the quantity to 30 once the client approves", then "the client approved" | kept as waiting, nothing changes; the second message makes the change |
| "Change the quantity to 30 zorp" | it could not read "zorp", so the quantity stays; "yes" makes the change |
| "5% off for 50 or more, 10% off for 100 or more", then "change the quantity to 60" | kept as rules on the quantity: 5% applies, ₩940,500 |
| "Tomorrow's meeting is at 3 pm", then "What time is tomorrow's meeting?" | 3 pm, as you told it; what you say comes before the built-in sample calendar, timetable and hotels, and an answer made of sample data says so |
| "Rent is 700 and internet is 50 a month, how much a year?" | 9,000, answered on the spot |
| "Loan: 300000000 won, 30 years, 4%", then "how long would it take at 2000000 a month?" | 17 years and 5 months; the stored plan stays |
| "Quote: 20 units at $15 each" | stays in dollars, $330 with VAT; currencies are mixed only at a rate you give |
| "Which is cheaper, 3 kg for 12000 or 5 kg for 18000?" | the price per unit of each, answered on the spot |
| "What is the margin if I buy at 3000 and sell at 10000?", "Solve 2x + 5 = 17", "What time is it in London when it is 9 am in Seoul on 2026-07-01?" | 70%; x = 6; 1:00 AM, summer time included |
| "Quote: 20 units at 15,000 won each", "Payslip: base pay 3,000,000", then "Make it 25 units and set the base pay to 2,000,000" | each value goes to the work it belongs to |
| "Undo the quote" after changing both | only the quote goes back; the payslip keeps its new value |
| "Take 20000 won off" | a money discount before VAT: 280,000 + 28,000 = ₩308,000, and the answer says where it was taken off |
| "Show the total for 10 to 30 units in steps of 10" | one line per case; nothing is stored |
| "Hmm that thingy whatsit" | says it can't read it and shows sentences that work on the job you have, such as “change quantity to 21” |
| "What is a 20% tip on $90 split between 4 people?" | $27.00 each, answered on the spot |
| "Cancel everything except the quote", then "Bring the payslip back" | the payslip moves to `cancelled/req/2`, then carries on where it stopped |
| "How far along are you?" with two jobs open | one line for each: steps done and what is next |
| "What is the difference between the net pay and the grand total?" | 2,910,000 − 330,000 = 2,580,000; nothing is stored |
| "How much less is it with a 20% discount than with 10%?" | 33,000, with both totals; nothing is stored |
| "Show the quote in Korean", "Write it up as a message to the client" | the stored values in the other language, or as text to copy; no model is needed |
| "Our budget is 5 million won", "We spent 1.2 million", then "How much is left?" | 3,800,000 won, with the facts it was worked out from |
| "Translate this into Korean: the quote is 20 units at 15000 won each" | goes to the model; without one it says so, and no number in the text becomes a value |

**Trips** · after `Plan my Busan business trip next week`, with the demo's own timetable and hotels

| You say | What happens |
| --- | --- |
| "How much is the trip?" | ₩700,000, with the fare, the hotel and the extras |
| "Switch to hotel B" | the hotel you pick is a condition of its own: ₩540,000 |
| "Set the budget to 300,000 won" | no hotel fits, so no total is settled; it names the cheapest plan, ₩460,000 |
| "keep the hotel under 100000 won a night" | a limit apart from the budget: hotel A, ₩460,000 |
| "add 50000 won for gifts" | a cost of its own, so only the total is worked out again: ₩750,000 |
| "how much for two people?" | ₩820,000, and how it was counted; nothing is stored |
| "can I fly instead?" | there are no flight times or fares, so it says that and the plan stays |
| "Also plan a trip to Daegu", then "Set the budget to 500,000 won" | both trips stay on `main`; it asks which one the budget is for |

**Lists of named items** · each item has claims of its own, so changing one recomputes that item and the totals only

| You say | What happens |
| --- | --- |
| "Quote: 4 chairs at 120,000 won each, 2 desks at 300,000 won each" | ₩1,080,000 before VAT, ₩1,188,000 with VAT; "Add 3 lamps at 20,000 won each" and "Remove the desks" follow |
| "10% off the chairs only", "No VAT on shipping" | the condition belongs to that item, so only that item and the totals are worked out again |
| "one more of each" | 5 chairs and 3 desks, one commit: ₩1,650,000 with VAT |
| "Expenses: lunch 12000, taxi 8500", then "the taxi was refunded" | the taxi counts 0: 12,000 |
| "Stock: pens 50, notebooks 20", then "sold 10 pens and 3 were returned" | 43 pens |
| "Quote: 3 laptops 1,500,000 won" | asks whether that is for each one or in total |
| "Quote: 4 chairs and 2 desks", then "chairs are 120,000 won and desks 300,000 won" | the prices left out are asked for, then worked out: ₩1,188,000 with VAT |
| "lunch 12000 won, taxi 8500 won, coffee 4500 won", then "How much in total?" | a list needs no heading: 25,000 |
| "Expenses: lunch 12000, taxi 8500, coffee 4500" | the total; "What is the biggest item?" answers lunch |
| "Set lunch and coffee to 13,000 and 5,000 respectively", "Take 500 off coffee", "Bring lunch down to 10,000" | each name takes its own value; 4,000; 10,000. "Raise lunch to 10,000" stores nothing when it is 12,000 already, and says so |
| "Swap taxi for bus 1,500", "I forgot snacks 3,000", "That was dinner, not lunch" | the item is replaced, added or renamed; a new name keeps the numbers and rewrites the results that say it |
| "What if I raise lunch by 1,000?", "What would it be without taxi?" | what that change would come to, next to what it is now; nothing is stored |
| "What is the difference between lunch and taxi?", "Is coffee bigger than taxi?", "What is the median?" | 3,500; "No"; 8,500 |
| "What share is lunch?", "What is the total without taxi?", "Which items are over 5000?", "Sort by amount" | 48%; 16,500; lunch and taxi; largest first. The list stays as it is |
| "Set the desk price to the same as the chair" | 120,000, worked out this once; "Always set the desk price to the same as the chair" keeps them linked |
| "Split a $90 dinner between 3. I paid $60 and Sam paid $30" | $30 each: the other one → I $30 |
| "Add the quote total to the expenses", then "Change the quantity to 30" | one job follows another: only that expense and the totals are worked out again |
| "Split the bill: Ann paid 30000, Ben paid 50000, Cho paid 10000" | 30,000 each: Cho → Ben 20,000 |
| "Schedule: planning 3 days, build 2 weeks, test 5 days, start Jan 4, 2027, weekdays" | dates per stage, each starting after the one before; public holidays are not considered, and it says so |
| "Delay build by 2 days", "Do build and test at the same time", "It must be finished by 2027-01-27" | moves what comes after; overlaps the two; holds back a change that would end later |
| "add a 2-day design stage between planning and build" | goes where you put it, and every stage after it moves |
| "January 11 is a holiday" | that day is skipped and every stage after it moves |
| "When do we have to start to finish by 2027-01-29?", "What are we doing on January 8?" | the latest first day; the stage of that day |
| "Scores: Kim 80, Lee 90, Park 70", "Stock: apples 10, pears 5", "Budget: income 3000000, rent 500000, food 400000" | "Who is first?" answers Lee; "Sold 3 apples and received 2 pears" leaves 7 of each; ₩2,100,000 left. Votes, grades, weighted averages, cash flow and vendor scorecards work the same way |
| "Recipe for 4: flour 200 g, sugar 100 g, eggs 2", then "Make it for 6" | 300 g, 150 g and 3 eggs |
| "Expenses: lunch 12000, taxi 8500", then "The budget is 30000" | 9,500 left, worked out again with every change |
| "Agenda: budget 20 minutes, hiring 30 minutes", "Subscriptions: Netflix 17000, YouTube 14900", "Portfolio: stocks 6000000, bonds 3000000, cash 1000000" | "If we start at 10 am, when does it end?" answers 10:50; ₩382,800 a year; 60%, 30% and 10%. Risks, rosters, goals, cost sheets, unit prices and checklists work the same way |
| "Laptop comparison: Alto price 1500000 weight 1.4 kg, Brio price 1200000 weight 1.9 kg" | a table with one claim per cell; "Which one is the lightest?" answers Alto |
| "Show it as a bar chart" | a text chart at most 60 columns wide |
| "Todo: write the report, send the mail, book a room", then "everything but the report is done" | the other two are marked done |
| "To-do: write the report, send the mail", then "Write the report is done" | a to-do list for this conversation; done is a commit |

A conversation whose Git files got damaged opens at its newest readable state, puts the damaged files aside and tells you which requests were lost.

API keys, tokens, passwords, database URLs, card numbers and Korean resident registration numbers in a message are masked before anything is committed.

## Quick start

```bash
git clone https://github.com/gogoymh/git-ontology-agent && cd git-ontology-agent && python3 -m goa install   # puts `goa` on PATH, no pip
goa demo                                      # the budget example above, offline
goa demo --mock                               # same, through simulated Anthropic + Typesafe APIs
goa demo --delay 0                            # no pauses between turns (default 0.8s on a terminal)
goa login claude                              # sign in with your Claude plan (or: goa login codex)
goa                                           # the terminal UI: talk to it while it works
goa ask "Plan my Busan business trip next week"   # one shot for scripts; --json for JSON lines
goa ask --verbose "Quote: 20 units at 15,000 won each"   # every step; without it only the start, long steps and the result
goa log                                       # the conversation as a git graph
goa state                                     # inspect ontology claims, branches, and policy
goa resume                                    # earlier conversations; goa resume 1 reopens the newest
```

The engine is Python 3.9+ with zero dependencies, standard library only. Answers follow your system language (`--lang ko`, `--lang en`, ...). As a library: `Agent(".goa", llm=..., decision=...)` with `submit()`, `tick()` and `run()`; add skills by subclassing `goa.skills.Skill`, or with no code at all as a JSON spec (below).

Two `goa ask` runs, or `goa serve` and `goa ask`, can share one conversation: every write takes the `.goa/goa.lock` file lock, and the second process picks up what the first one wrote. One that waits longer than `GOA_LOCK_TIMEOUT` seconds (default 30) names the holder and exits 1.

### Declarative skills

A new offline domain is one JSON file: the claims, what each `depends_on`, and how its value is computed from a small fixed set of operations (`ref`, `sum`, `mul`, `sub`, `div`, `pow`, `ceil`, `round`, `money`, `min`, `max`, `count`, `filter`, `join`, `lookup`, `lte`, `gte`, `eq`, `if`, `format`). No `eval`, no Python. Routing, corrections, partial recomputation and the 3-way merge work as for the built-in skills.

```json
{
  "name": "garden",
  "title": "Garden plan",
  "triggers": ["garden"],
  "inputs": [{"id": "garden.beds", "type": "Constraint", "label": "beds", "default": 2,
              "parse": "number", "keywords": ["beds"]}],
  "claims": [{"id": "garden.soil", "type": "Finding", "label": "soil bags", "depends_on": ["garden.beds"],
              "value": {"mul": [{"ref": "garden.beds"}, 3]}}]
}
```

```bash
GOA_SPECS=~/my-specs goa ask "Plan the garden with 4 beds"   # soil bags: 12
goa tools                                                     # built-in specs and yours
goa tools --check-specs ~/my-specs                            # does each spec read its own examples? exit 1 if not
```

Give a spec `examples` and it grades itself: `{"text": "행사 60명, 예산 200만원", "lang": "ko", "expect": {"event.guests": 60, "event.budget": 2000000}}` must read exactly those inputs and nothing else (add `"mentions": true` to require the spec notices the text). `goa tools --check-specs` prints the spec, the example, and got vs. expected for every mismatch. Numbers like `2,000,000`, `200만`, `2m` or `15k` bind one-to-one to the nearest keyword in the same clause; unit words (`원`, `won`, `명`, `%`) bind only to the number right before them. The test suite also grades every spec automatically: changing any one input recomputes exactly its transitive `depends_on` closure.

Use `"measure": "cm"` to declare the base unit of a measured input. GOA reads compatible units and compound amounts, so `height 1 m 75 cm` is stored as 175 cm and `2 hours 30 minutes` as 2.5 hours for a meeting. A mismatched unit leaves the input waiting for clarification. Say “reduce the height by 50 mm” to subtract 5 cm, or “what is the height in meters?” to read the saved value in another unit. An annual rate declared with `"measure": "%/year"` reads 0.5% per month as 6% per year and shows the conversion.

Fifty-seven built-in domains live in [`goa/specs`](goa/specs): event preparation, release checklist, hiring plan, marketing campaign, sprint plan, expense report, office move, product launch, customer onboarding, quote/invoice, loan repayment, meal plan, subscription break-even, inventory reorder, training course, household move, ad budget split, payroll, content schedule, bus charter, savings goal, room painting, profit and loss, depreciation, ROI, pricing, BMI, fuel cost, NPV, savings deposits, customer lifetime value, deposit-to-rent conversion, meeting cost, freelance withholding, card installments, conversion rate, travel time, staffing, severance pay, electricity bill, stock profit, brokerage fee, capital gain, tiles, basal metabolic rate, refund, overtime pay, weekly holiday pay, server cost, ad results, A/B test, average order value, rental yield, import duty, concrete, reading plan and uptime. Those that simplify a legal formula, such as severance pay, say so in the answer. Say "move the venue to Rooftop" mid-way and only the venue capacity, fee and seating are recomputed; catering and welcome kits keep their value, origin and time. A spec with a dependency cycle, an unknown id or an unknown operation is refused when it loads, with an English error.

A claim's `value` can compute with `sum`, `sub`, `mul`, `div`, `min`, `max`, `ceil`, `round` and `pow` (`{"ceil": {"div": [61, 45]}}` is 2). Give a number input `min` and `max`, and `"currency": "KRW"` for money: a value outside them, `1/2` or `$250` is never replaced by the default. The answer says why it was not used, and the request stays open until you give another one. A division by zero or a non-finite result is never confirmed.

**Finished work stays editable.** After the merge, "lower the budget to 500,000 won" opens a new `req/<n>` from `main` that corrects that one input and recomputes only its dependents; if two finished jobs could take it, GOA asks which. "What is the grand total?" is answered from the confirmed values on `main` with the request they came from, and nothing is recomputed. A request another domain owns, or "a separate new quote", opens its own branch and leaves the open work untouched.

### Auditing committed state

Use `goa state --repo PATH --audit --ref main --history 100` to inspect up to
100 committed snapshots along the first-parent history, newest first. The audit
pins each starting commit and leaves refs unchanged. Repeat `--ref` to inspect
histories in the supplied order. Each multi-ref row identifies the requested
ref and the snapshot SHA. Omit `--history` to inspect just the tips.
Add `--json` for a row per snapshot. Exit status 0 means every row passed.
Status 1 means a ref or state could not be read, dependencies are missing or
cyclic, or a confirmed Finding or Decision depends on an invalid or conflicting
input or an in-progress Finding. The `stale` list identifies those confirmed results. A held conflict
alone does not fail the audit.

Pass `--redundant` with `--audit` (`goa state --repo PATH --audit --redundant`) to include redundant transitive `depends_on` edges while keeping the default `--audit` schema unchanged when omitted. Use `goa state --repo PATH --merge-preview req/1 [--json]` to preview a branch's 3-way merge into `main` (added and changed claims, stacked constraints, conflicts, cross-branch stale results, and merge readiness) without moving Git refs or calling paid APIs, `goa state --repo PATH --impact CLAIM_ID [--ref REF] [--json]` to trace upstream causes, provenance, history, and downstream dependents (exiting with status 1 when the claim is missing), `goa state --repo PATH --simulate [Type:]CLAIM_ID=VALUE [--simulate ...] [--mode correct|supplement] [--merge-into REF] [--ref REF] [--json]` to run a read-only counterfactual change simulation in memory (with optional 3-way merge preview), `goa state --repo PATH --trace [CLAIM_ID] [--ref REF] [--history N] [--json]` to inspect the requirement-to-verification traceability graph or a claim's first-parent Git commit lineage, and `goa state --repo PATH --safety [--min-confidence FLOAT] [--required CLAIM_ID] [--ref REF] [--json]` to check semantic conflicts, counterfactual assumption blast radius, and unresolved issues in one pass (exiting with status 1 when issues exist and 0 when clean). Over `goa serve`, `{"type": "preview_merge", "branch": "req/1"}`, `{"type": "impact", "claim_id": "plan.hotel", "ref": "main"}`, `{"type": "simulate", "changes": [...], "ref": "main", "mode": "correct", "merge_into": "main"}`, `{"type": "trace", "ref": "main", "claim_id": "plan.hotel", "history": 50}`, `{"type": "safety_audit", "ref": "main", "min_confidence": 0.7, "required_ids": []}`, and `{"type": "recheck"}` emit `merge_preview`, `impact`, `simulate`, `trace`, `safety_audit`, and `rechecked` events.

Compare independent alternatives with one read-only call. Pass a JSON array to the CLI.

```sh
goa state --repo PATH --merge-into main --simulate-batch '[
  {"name":"budget-20","changes":[{"id":"budget","value":20}]},
  {"name":"budget-30","changes":[{"id":"budget","value":30}]}
]'
```

The serve `simulate` request and the MCP `goa_simulate` tool take the same array in
`alternatives`, with optional `ref`, `mode`, and `merge_into`. Each alternative has
a unique `name` and an ordered `changes` array. A batch accepts up to 100 alternatives
and up to 100 changes per alternative. It returns `ref`, `sha`, `short`, and
`results` in input order. Each row includes `name` and either the single-simulation
`result` or an `error`. When a virtual merge introduces or retains a missing
dependency or cycle, `merge_preview.ready_to_merge` is false and
`merge_preview.dependencies` contains the evidence.

With `--safety`, repeat `--ref` to inspect several snapshots or pass `--history N` to inspect up to N first-parent commits per ref, newest first. Batch JSON contains ordered rows with the requested ref, resolved SHA, and audit result or error. In serve and MCP, use `refs` in place of `ref`, or pass `history` with either form. Both return `{"rows": [...], "ok": ...}` in batch mode. Confidence and required IDs apply to every snapshot. State and safety audits report malformed JSON, including duplicate object keys and non-finite numbers, as errors for the affected snapshots.

A safety report also includes `missing` (claim ID and unmatched dependency pairs),
`cycles` (closed paths of claim IDs), and `stale` (confirmed Finding or Decision
IDs downstream of unresolved inputs). Any nonempty list fails the snapshot.
CLI text displays all three lists, and CLI JSON, serve, and MCP carry the same
fields. The audit reads committed state without editing it.

Run `python3 -m tests.snapshot_stream_benchmark` to measure Python allocation
peaks and wall-clock time for 40 and 400 first-parent snapshots with distinct
256 KiB values. The fixture is committed before tracing starts. The benchmark
checks the full result and order and enforces a peak below 20 MiB at 400 snapshots.
To measure the legacy implementation, copy the benchmark module into a checkout
of `008e9bc` and run the same command with `--baseline`. Tracing excludes Git
child memory. The reader retains diagnostics for the result rows and processes
one complete blob at a time, so a single large blob can still raise the peak.

## Terminal UI

`goa` on a terminal opens a React UI built with [Ink](https://github.com/vadimdemedes/ink), the approach Claude Code takes. It runs the engine as a child process and draws what the engine reports.

```text
╭───────────────────────────────────────────────────────────────╮
│ ●━━╮  Git Ontology Agent v0.1.0                               │
│ ┃ ━━  every request is a branch, every answer is a merge      │
│ ●━━╯  claude-code · sonnet · judge llm/claude-code · you/.goa │
╰───────────────────────────────────────────────────────────────╯

R1 › Plan my Busan business trip next week
   ◐ Busan trip plan: checking KTX timetable first.
     interim · req/1@5f6e368

R2 › Oh, keep the budget under 500,000 won
   ◐ KTX is set: Tue 08:00 KTX (Seoul→Busan). Applying your
     ₩500,000 budget, I'm picking the hotel again.
     interim · req/1@0cbc2c6 · k1 supplement

 ⠼ req/1 Busan trip plan · hotel.candidates: redo (Hotel A, B)
╭───────────────────────────────────────────────────────────────╮
│ ›  Talk any time, even while it works                         │
╰───────────────────────────────────────────────────────────────╯
 enter send · /resume · /help      claude-code · 1 open request
```

- **The prompt never locks.** A message sent mid-task gets in between two work steps, and every open `req/<n>` shows its latest commit live.
- **It reads like a chat.** Interim answers are amber `◐`, final answers green `●`, and each names the commit it was written from.
- **Connect once.** The first run lists your sign-ins and API keys; pick one with ↑↓ and enter and it is remembered. `/connect` switches later, `/log` shows the git graph.
- **Picks up where you left off.** A restart replays the last 50 turns from git and fills ↑↓ with your past messages; `/history [N]` loads older ones. A question GOA asked that you have not answered yet stays pinned above the prompt, which says your next message answers it.
- **Find an earlier request.** Open `/timeline` to browse requests newest first or type `/search budget under` to find that phrase in requests and answers. Use ←/→ for more pages, ↑/↓ and Enter to open a result, or go straight to `/timeline R2`. The detail view shows the original request, recorded interim and final answers, and their Git sources when available. Press Esc to return to the conversation.
- **Clear and start fresh.** `/clear` resets the current conversation to a clean repository (next request starts at `R1`) while keeping your model and effort settings, and archives the previous conversation so `/resume` can still bring it back.

- **Resume any conversation.** `/resume` lists your earlier conversations, newest first, with their first request; pick one and it opens with its turns replayed, ready for the next message. `/resume 2` opens the second at once, and `goa resume` does the same from the shell.
- **No surprises.** Without Node.js 22+ or a built UI, `goa` falls back to the plain-text `goa chat`, which opens with any question you have not answered yet; `goa ask` says in one line when it takes your message as that reply, and both say so when they ask back and leave the question waiting. From a clone, `goa ui` builds it once (`npm --prefix ui install`). The UI logs to `GOA_UI_LOG` (default `<tmp>/goa-ui.log`).
- **Switch models mid-chat.** In `goa chat`, `/model` lists the models of the engine you run and `/model opus` switches the next request; `/effort high` sets Claude Code's `--effort` or Codex's `model_reasoning_effort`. Both are kept for the next run, and answers wrap to your terminal by display width, so Korean, Chinese and Japanese stay tidy.

Other front ends can drive the same engine: `goa serve` reads `{"type": "submit", "text": "..."}` lines on stdin and writes `ready`, `history`, `user`, `answer`, `step`, `tasks`, `state` and `error` events (`{"type": "history", "limit": N}` pages back; `{"type": "state", "ref": "main"}` inspects claims) as JSON lines, with logs on stderr. While a clarifying question waits for a reply, also after a restart, `ready` and `tasks` carry it as `pending` (`{"n": 2, "question": "..."}`, otherwise `null`). When `goa serve` stops, at end of input or on `{"type": "quit"}`, its last line is `{"type": "done", "pending": ...}`, so a front end knows whether its next message answers a question left waiting without remembering the last `tasks`. `goa ask --json` writes the same events and ends on `{"type": "done", "pending": ...}` too. If three steps fail in a row once the input has ended, `goa serve` gives up: its last line is an `error` event instead of `done` and the exit code is 1, as when `goa ask --json` fails. The requests it left open stay on their `req/<n>` branches, and the next start goes on with them. A message that fails, for example when `claude` is not installed, ends `goa serve` the same way at end of input, after the rest of the work is done, unless the same message was sent again and applied. `{"type": "quit"}` stops now and still ends on `done` with exit code 0. A request that fails after its "started" answer is closed as `cancelled/req/<n>` with one commit that names the error, an answer on `answers` says it could not start, and `main` is untouched, so sending it again starts over as `req/<n+1>`. A `req/<n>` left by a process that stopped before opening its request is closed the same way at the next start.

To browse without replaying turns, send `{"type":"timeline","id":1}`,
`{"type":"search","id":2,"query":"budget under"}`, or
`{"type":"request_detail","id":3,"n":2}`. Each emits a
`conversation_lookup` event with the same `id`. List and search results
carry `rows` and `next_before`. Send that request number back as `before`
to continue paging. Detail results carry the original `text` and `answers`.
GOA indexes request numbers by commit for the current `answers` head. Browsing
loads only the page’s originals. Search reads one body at a time and stops
after finding the next page boundary.

Run `python3 scripts/benchmark_conversation_lookup.py --base 526860c` to compare
320 and 3,200 requests with 4 KiB each for the question and answer. Each
operation starts with a newly opened agent. The benchmark reports first-call
CPU time, median CPU time over three repeats, and peak Python allocations
for first and repeated calls. Agent startup is outside the measurements.

## MCP

After installing GOA, register `goa mcp` as a local stdio server in your MCP client. For clients with an `mcpServers` JSON config, add this entry and replace the repository path with an absolute path for the conversation. Use the absolute path to the Python interpreter that installed GOA if your client cannot find it.

```json
{
  "mcpServers": {
    "goa": {
      "command": "python3",
      "args": ["-m", "goa", "mcp", "--repo", "/absolute/path/to/goa-conversation", "--llm", "offline", "--decision", "local"]
    }
  }
}
```

- `goa_ask` takes `{"messages": ["Plan my Busan business trip next week", "Keep the budget under 500,000 won"]}` and returns interim and final answers with Git source and answer commits. All messages are submitted in order before the engine runs the work. If `needs_clarification` is true, `pending` holds the waiting question (`{"n", "question"}`) and the next call answers it; the question waits in git, so a restarted server still takes it as the reply.
- `goa_history` takes `{}` for recent turns. Set `limit` to change the page size and pass `next_before` from the result as `before` to read an older page.
- `goa_state` takes `{}` (or `{"ref": "req/1"}`) and returns the ontology claims, branches (`open`, `merged`, `cancelled`), `policy`, and any `pending` clarifying question at that ref or commit.
- `goa_preview_merge` takes `{}` (or `{"branch": "req/1"}`) and previews the 3-way ontology merge of an open or cancelled request branch into `main` (`added`, `changed`, `stacked_constraints`, `conflicts`, `stale`, `semantic_conflicts`, `ready_to_merge`) without modifying Git refs.
- `goa_impact` takes `{"claim_id": "plan.hotel"}` (with optional `"ref"`, default `"main"`) and returns the resolved `ref`, `sha`, `short`, upstream dependency chain, provenance, correction history, and downstream dependents.
- `goa_audit` takes `{}` (or `{"refs": ["main", "req/1"], "history": 30, "redundant": true}`) and audits committed snapshots for missing dependencies, cycles, stale confirmed results, and optional redundant edges, returning `{"rows", "ok", "redundant"}` without modifying Git refs.
- `goa_diff` takes `{}` (or `{"ref": "req/1"}`) and returns the structured ontology claim diff (`added`, `changed`, `removed`) against the branch base or parent commit without modifying Git refs.
- `goa_safety_audit` takes `{}` (or `{"ref": "main", "min_confidence": 0.7, "required_ids": [...]}`) and runs semantic conflict detection, counterfactual assumption auditing, and unresolved issue checks in one read-only call, returning `{"ref", "sha", "short", "ok", "semantic_conflicts", "assumptions", "unresolved", "missing", "cycles", "stale"}`.
- `goa_simulate` takes `{"changes": [{"id": "trip.city", "value": "Daegu"}]}` (with optional `"ref"`, `"mode"`, and `"merge_into"`) and runs a read-only counterfactual change simulation without modifying Git refs, returning `{"ref", "sha", "short", "mode", "applied", "invalidated", "kept", "semantic_conflicts", "dependencies"}` plus `"merge_preview"` when `"merge_into"` is set.
- `goa_trace` takes `{}` for the requirement-to-verification traceability graph (`{"ref", "sha", "short", "nodes", "edges", "requests", "summary"}`) or `{"claim_id": "plan.hotel", "history": 50}` for upstream/downstream causes and the claim's first-parent Git commit `timeline`.
- `goa_policy` takes `{}` to read `policy.yaml` thresholds (`{"policy", "changed": ""}`) or `{"key": "relation_confidence", "value": 0.85}` to update and commit a threshold on `main`.
- `goa_recheck` takes `{}` to re-run verification checks on open tasks held after a failed claim check and merge those that pass, returning `{"answers", "in_progress", "held_on_checks"}`.
- `goa_stop` takes `{}` (or `{"branch": "req/1"}` / `{"branch": "all"}`) to cancel open request branch(es) into `cancelled/req/<n>` without merging into `main`, returning `{"stopped", "target"}`.
- `goa_restore` takes `{"branch": "cancelled/req/1"}` (or `"req/1"`, `"1"`) to reopen a cancelled request branch back to `req/<n>` with its history intact, returning `{"n", "branch", "title", "base"}`.

The example uses the offline demo skills. Choose `--llm auto --decision auto` to use your [configured provider](#providers). Use one running server per conversation repository. Omit `--repo` for a temporary conversation that is removed on normal shutdown.

## Tool-use benchmarks (MultiVerse)

`goa bench` serves GOA as an OpenAI-compatible model, so tool-use benchmarks such as Google DeepMind's [MultiVerse](https://github.com/google-deepmind/MultiVerse) can run against it. MultiVerse runs its own tool loop and calls a self-served model at `127.0.0.1:8777`, which is where `goa bench` listens. An upstream model with Chat Completions tool calling picks the tools. Each new user turn goes to a GOA agent first. The agent records the turn on git (`req/<n>`, `cancelled/req/<n>`) and judges how it relates to earlier turns (k1–k5). That routing reaches the upstream model as a short *GOA ledger* system message: the latest correction wins, and a cancelled request is never acted on.

```bash
# 1. In the MultiVerse checkout: register GOA as a model
python3 -m goa bench --print-config > multiverse/model_registry/configs/goa.json

# 2. Serve it (any OpenAI-compatible upstream: openai, xai, meta, openrouter, opengateway, or --upstream URL --model M)
python3 -m goa bench --llm openrouter:z-ai/glm-5.2 --repo ./bench-runs

# 3. Evaluate (multi-turn settings exercise the routing)
uv run multiverse eval --eval_name goa-debug --agent_model goa --settings ST --limit 1
```

`--repo` keeps one git repository per episode, so `goa log --repo bench-runs/<id>` and `goa state --repo bench-runs/<id>` show how GOA read each turn. `--decision` picks the model that routes the turns. OpenGateway uses its Decisions API by default. Other upstreams default to `local`, which makes no call. Requests with `stream: true` get server-sent events.

## Providers

OpenGateway uses one key for Chat Completions and Decisions. Set `OPENGATEWAY_API_KEY` in your shell or in a file selected by `GOA_ENV_FILE`. Set `GOA_OPENGATEWAY_MODEL=openai/gpt-4o` for work and replies and `GOA_OPENGATEWAY_DECISION_MODEL=sionic-ai/decider-4b` for routing and conflicts.

```sh
python3 -m goa ask --llm opengateway "Plan my Busan trip"
python3 -m goa bench --llm opengateway:openai/gpt-4o
python3 -m goa demo --mock --llm opengateway --decision opengateway
```

Two ways in: sign in with the plan you already pay for, or bring an API key. Any LLM does the work and writes the answers, any decision model judges. Mix freely: `--llm codex --decision openrouter`.

| Sign in `--llm` | Runs on | Sign in with |
| --- | --- | --- |
| `claude-code` | your Claude subscription, through Claude Code (`claude -p`) | `goa login claude` |
| `codex` | your ChatGPT plan, through the Codex CLI (`codex exec`) | `goa login codex` |

goa never reads or stores an OAuth token. The official CLI signs in and keeps its own credentials, and goa only hands it a prompt on stdin. Routing, judging and replies run with no tools, no saved session and an empty working folder. A work step works in the folder you started `goa` in (the one holding `.goa`, or `GOA_WORKSPACE`): it reads, edits and runs commands there (`Read`, `Glob`, `Grep`, `Edit`, `Write`, `Bash` for Claude; Codex's `workspace-write` sandbox), so "explain this repo" is answered from its files and "add a test for it" is done, not described. `GOA_WRITE=0` keeps it read-only. By default, GOA reads both the user-wide global `AGENTS.md` (`~/.config/goa/AGENTS.md` beside `goa/env`, or `GOA_GLOBAL_AGENTS_MD`) and project `AGENTS.md` files (walking from the git repository root down to the working folder) into the worker's system prompt across all online providers—both sign-ins and API keys—while keeping routing and replies clean; set `GOA_AGENTS_MD=0` to disable it. Each work step and reply carries the latest turns of the conversation, read from `answers`, so a follow-up such as "make that shorter" knows what it refers to. It withholds `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` so the subscription is billed rather than a key in `.env`. `goa auth` lists every sign-in and key with what `auto` would pick; `goa auth --use codex` saves the default.

With `--llm auto` (the default for `goa`, `ask`, `chat` and `serve`) the order is: `GOA_LLM`, then the default you saved, then a ready sign-in (Claude, then Codex), then the first API key, then offline. The judge follows the model you connected (`llm:claude-code`), uses the corresponding Decisions API for `opengateway` or `openrouter`, and stays `local` offline.

| LLM `--llm` | Key | Default model |
| --- | --- | --- |
| `openai` | `OPENAI_API_KEY` | `gpt-5.1` |
| `anthropic` | `ANTHROPIC_API_KEY` | `claude-sonnet-5-5` |
| `gemini` | `GEMINI_API_KEY` | `gemini-2.5-flash` |
| `xai` | `XAI_API_KEY` | `grok-4` |
| `meta` | `LLAMA_API_KEY` | `Llama-4-Maverick-17B-128E-Instruct-FP8` |
| `opengateway` | `OPENGATEWAY_API_KEY` | `openai/gpt-4o` |
| `openrouter` | `OPENROUTER_API_KEY` | `openrouter/auto` |
| `offline` | none | built-in demo skills and templates; other requests are answered as not possible offline |

No key yet? `--mock` answers every provider's real request shape locally, so the online path (`LLMSkill`, answer prompts, decision parsing) runs with no key and no network: `goa demo --mock --llm gemini --decision openai`.

| Decision model `--decision` | Key | How |
| --- | --- | --- |
| `typesafe` | `TYPESAFE_API_KEY` | native Jev API, `typesafe/jev-1.14` |
| `openai` | `OPENAI_API_KEY` | OpenAI Decisions API (`predicate` / `choice`), `gpt-6-luna` |
| `gemini` | `GEMINI_API_KEY` | structured output with an enum schema, temperature 0 |
| `cloudflare` | `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN` | Workers AI JSON-schema mode |
| `opengateway[:model]` | `OPENGATEWAY_API_KEY` | OpenGateway Decisions API (default `sionic-ai/decider-4b`) |
| `openrouter`, `openrouter:cloudflare/clef`, `openrouter:typesafe/...` | `OPENROUTER_API_KEY` | OpenRouter Decisions API (default `typesafe/jev-1.14`) |
| `openrouter:google/gemini-2.5-flash`, ... | `OPENROUTER_API_KEY` | any OpenRouter chat model that supports strict JSON schema, temperature 0 |
| `aimlapi` | `AIMLAPI_API_KEY` | Jev-shape gateway |
| `llm:anthropic`, `llm:xai`, ... | that LLM's key | JSON-schema judgment |
| `local` | none | deterministic keyword + ontology heuristic; a cancel must be a stop of its own ("stop it", "cancel the Busan trip"), so "how do I stop a nosebleed?" stays a request |

Every backend returns the same typed answer (`choice` + `confidence` + `probabilities`, or `noul` in [0, 1]); a refusal becomes confidence 0, which makes the agent ask. Keys and defaults can live in `./.env` (see [`.env.example`](.env.example)); shell variables win. Override models with `GOA_<PROVIDER>_MODEL` (`GOA_CLAUDE_CODE_MODEL`, default `fable`; `GOA_CODEX_MODEL`, default the highest-priority visible local model supporting high effort, falling back to your Codex config; `GOA_OPENROUTER_DECISION_MODEL` for the judge) and endpoints with `OPENAI_BASE_URL`, `TYPESAFE_URL`, `OPENAI_DECISIONS_URL`, `OPENROUTER_DECISIONS_URL`. Both sign-in providers default to high reasoning effort. Local loopback endpoints (`127.0.0.1`, `localhost`, `::1`) do not require an API key. `--mock` simulates `claude -p` and `codex exec` too, so the sign-in path runs with neither installed.

### What the model does, and what GOA does itself

With a model connected GOA still computes what it can compute, and the model does the rest.

- **No model call for sums.** Quotes, payroll, lists, "what is 15% off 80000?", and every question or correction about a settled value are answered from the state in Git. Writing, code and research go to the model.
- **Formulas instead of arithmetic.** A model writes `"formula": "trip.people * trip.meal"` on a numeric result and GOA works it out. Correct one input and only what depends on it is computed again, without the model.
- **Your words stay yours.** A work step cannot overwrite a condition or value you gave, a request, or GOA's own records. If the model wanted another value, the answer shows both.
- **Grounded answers.** An amount, rate or date that is not in the stored state is never sent; a plain template answer goes out instead.
- **Outages lose nothing.** A dropped connection is retried, a malformed reply is asked for again with the reason, and a decision model that is down is replaced by the offline judge. If the work still fails you get one plain sentence, `main` stays as it was, and sending the message again carries on.
- **Bounded prompts.** Work prompts stay within 24,000 characters however long the conversation is (a longer message of your own is sent whole).

## Development

```bash
python -m unittest discover -s tests -t . -q    # no network
python scripts/test_timing.py                   # same tests; fails a module over 30 s, over its CPU budget, or with none
sh .preconquer/merge-check.sh                   # what Preconquer runs before it merges a mission (150 s a module)
npm --prefix ui install && npm --prefix ui test # the UI against a scripted engine, no Python
npm --prefix ui run test:e2e                    # the UI against the real Python engine
GOA_LOG=debug goa demo                          # English logs for every step (none on screen without it)
```

### Benchmark

57 fixed cases in [`benchmarks/tasks.json`](benchmarks/tasks.json) score relation judgment, invalidation, 3-way merge and end-to-end scenarios, plus p50 latency for submit, tick, a full scenario and a `goa serve` round-trip. No network, no window focus.

```bash
python3 scripts/benchmark.py --compare            # run and compare with benchmarks/baseline.json; exit 1 on regression
python3 scripts/benchmark.py --write-baseline     # record a new baseline after an intended change
python3 scripts/benchmark.py --compare-files old.json new.json   # compare two saved results
python3 scripts/benchmark.py --suite merge --case <id> --json    # reproduce one case
python3 scripts/benchmark_ontology_scale.py --base dc2c516       # compare five CPU samples on reverse chains
python3 -m unittest tests.test_ontology_scale -q                  # graph diagnostics and stale-answer regressions
```

A regression prints the metric, suspect modules and the exact command to reproduce it. Latency is recorded on both the wall clock and CPU time (process plus git children), and judged on CPU time when both results have it (defaults allow no accuracy drop and up to +50% and +50 ms on p50).

Every merge into the work branch is benchmarked by [`scripts/bench_watch.py`](scripts/bench_watch.py): it exports the merged commit with `git archive`, runs the suite headless and compares with the previous run. A latency flag is re-measured side by side against the previous commit, and `last.json` keeps the lowest latency measured for the commit so machine load neither files a false regression nor inflates the next baseline. Results live in `.git/goa-bench/`; a confirmed drop writes `regression.md`, which a Preconquer workflow turns into an issue.

```bash
branch="${PRECONQUER_WORK_BRANCH:-$(git config --get preconquer.workBranch)}"
git show "$branch:scripts/bench_watch.py" | python3 - --ref "$branch"
```

Competitor repos ([openclaw](https://github.com/openclaw/openclaw), [hermes-agent](https://github.com/NousResearch/hermes-agent) and the oh-my harnesses for Claude Code, Codex and OpenCode) are watched daily by [`scripts/scout_watch.py`](scripts/scout_watch.py). It writes `.git/goa-scout/digest.md` with every new release and feature commit, linked; the Preconquer workflow [`Competitor scout`](scripts/competitor-scout.workflow.json) hands it to an agent that files at most three non-duplicate suggested tickets, and skips the agent on a quiet day.

The UI ships only permissively licensed packages (MIT, ISC); `node ui/scripts/license-check.mjs` fails the build otherwise.

The banner is built by `scripts/make_banner.py` from Codex-generated art; candidates live in [`docs/assets/candidates`](docs/assets/candidates).

The Korean intro deck ([`docs/goa-intro-ko.pptx`](docs/goa-intro-ko.pptx)) is rebuilt with `npm --prefix scripts ci && node scripts/make_deck_ko.js` (pins `pptxgenjs`, MIT).

## Out of scope (for now)

- Long-term memory after a session ends (`main` can grow into a memory store later)
- Several agents working together (swarms, group routing)
- Data in external files or databases

### Ideas for later

These are ideas only: not designed, planned or built.

**Long-term memory**

- When a session ends, keep only confirmed decisions and constraints on `main`, and load just the relevant ones next time.
- Tag each memory with its source request and date, and invalidate an old one when something newer conflicts with it.
- Let the user view and delete memories ("what do you remember?", "forget that").

**Several agents working together**

- Assign a different agent (Claude, Codex and so on) to each request branch.
- Have one agent build and another review before the merge.
- Use claim dependencies to notify only the agents that rely on a changed premise.

**Data in external files or databases**

- Attach a hash of the source file to a claim, and recompute the claim when the file changes.
- Store the query and its run time with a database result, and check it again once it is stale.

**Evaluation set**

- Measure how accurately ambiguous Korean and English follow-ups are related to earlier requests, and compare cost and time with redoing everything.

## License

[MIT](LICENSE)

---

Made by [Goyo Drive](https://goyodrive.com/).

<!-- yuniverse:start -->
<p align="center">
  <a href="https://github.com/gogoymh/yuniverse"><img src="https://raw.githubusercontent.com/gogoymh/yuniverse/main/assets/yuniverse-banner.svg" alt="Part of Yuniverse" width="100%"></a>
</p>
<!-- yuniverse:end -->
