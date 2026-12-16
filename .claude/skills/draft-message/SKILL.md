---
name: draft-message
description: Draft a Teams, Slack or email message for the case (customer, CSIRT, internal team) with every factual claim checked by an independent verifier before the draft is offered. Use when the user runs /draft-message or asks to draft, write, reply to or phrase a message, update, request or answer for anyone outside this session.
argument-hint: <channel> <audience> <what it needs to say>
---

# /draft-message: claims checked before the draft is offered

A posted message can't be taken back, so it has to be right the first time. Every factual
claim in the draft is checked **before** the user sees it, including claims taken from
`CASE.md` or a teammate's tracker.

## Steps

1. **Sync and read.** `git fetch`. Read the `CASE.md` sections and trackers the message is
   about as they are on `origin/main` now. Check `05_handoff/` for earlier messages in the
   same thread. Never change approved or sent text listed in `CLAUDE.md`.
2. **List the claims.** Write down every factual statement the message will make (numbers,
   times with time zone, hosts, "we see / we found / no sign of", causes, what succeeded
   or failed), numbered, each with the evidence pointer it rests on. Requests and
   questions count too: the reason given for a request is a claim.
3. **Verify independently.** Launch the `claim-verifier` agent (foreground) with the
   numbered claims as worded and the evidence pointers (alias, path, file, commit). Don't
   pass your reasoning or the conclusion you expect. For one or two claims you can
   settle with a single command, you may run that check yourself instead. Note which.
4. **Word it to the evidence.**
   - VERIFIED: state it plainly.
   - CORRELATED: the sentence itself carries the strength ("strongly correlated, not a 1:1
     match", "consistent with"), and says what it rests on if that's short.
   - OVERSTATED or CONTRADICTED: use the verifier's wording, or drop the claim.
   - NOT CHECKED: leave it out, or word it as unconfirmed. Never as fact.
   - No internal tool names, file paths, PR numbers or customer domain names in external
     messages unless the user asks.
5. **Fit the channel.**
   - Teams / Slack: short. 3-8 lines, no headings, no tables unless asked; a request first
     states what is needed, then why in one line.
   - Email: subject line plus short paragraphs; only the detail the recipient acts on.
   - Match the user's language and tone in the thread. Ask before adding anything they
     didn't ask for.
6. **Present** the draft, then below it a separate block **"Claim check (internal, not for
   sending)"**: one line per claim with its verdict and evidence. If anything is NOT CHECKED,
   say so above the draft.
7. **Save** only when the user says so: `05_handoff/<YYYY-MM-DD>-<channel>-<topic>-DRAFT.md`
   with the claim-check block below a `---`. When the user says it was **sent or approved**,
   save the final text as sent, add the file to the approved-text list in `CLAUDE.md`
   (whole file, or "down to the `---`"), and record it in `CASE.md`. Then commit per
   `CLAUDE.md`.

## After a message is posted

The posted text stands. If it turns out to be wrong, record the correction internally in
`CASE.md` (and in the analysis), and tell the user once, briefly. Don't propose a follow-up
to the recipient unless the user asks for one.
