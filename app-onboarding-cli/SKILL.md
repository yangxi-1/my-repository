---
name: devx-app-onboarding
description: >
  Onboard Substrate/M365 applications via the devx CLI — create apps,
  configure metadata, submit review gates, and publish through rings.
  Handles the full lifecycle from initial registration to production rollout.
domain: app-onboarding
confidence: high
source: authored
created: 2026-05-22T15:30:00+08:00
last_validated: 2026-05-22T15:30:00+08:00
---

# DevX App Onboarding Skill

## When to Invoke This Skill

### Trigger Phrases

- "onboard my app to Substrate"
- "create a new app in DevCenter"
- "submit design review / security review / privacy review / network review"
- "check my app onboarding status"
- "publish my app to SDFV2 / MSIT / WW"
- "advance my app to the next ring"
- "configure my app's repo / team / service"
- "upload design document"
- "what gates are pending for my app?"
- "help me get through onboarding"

### Scenario Matrix

| User Intent | Action |
|-------------|--------|
| User wants to **start fresh** — no app ID | → Run `devx create` or `devx apponboard` wizard |
| User **has an app ID** and asks about status | → Run `devx status <id>` first, then advise |
| User wants to **submit a specific gate** | → Run `devx gate submit` with the right flags |
| User wants to **configure** app metadata | → Run `devx configure <step>` |
| User wants to **publish** after gates approved | → Run `devx publish <id> --ring <ring>` |
| User is **confused** about next steps | → Run `devx status <id>`, read the suggested actions |

---

## Decision Flow: Status First or Execute First?

```
User request arrives
  │
  ├─ User has an app ID?
  │    ├─ YES → Run `devx status <id> --format json` FIRST
  │    │         ├─ Parse setup completion (e.g., "3/5 steps done")
  │    │         ├─ Parse gate statuses per ring
  │    │         └─ THEN decide what to do based on current state
  │    │
  │    └─ NO  → Ask user: "Do you want to create a new app or resume an existing one?"
  │              ├─ New app → `devx create` or `devx apponboard`
  │              └─ Resume  → Ask for App ID, then status check
  │
  ├─ User asks to submit a gate?
  │    └─ Run status first to verify:
  │         ├─ Is setup complete? (5/5 steps) — if not, complete setup first
  │         ├─ Is the gate already approved? — if yes, tell user, skip
  │         ├─ Is the gate pending? — if yes, ask if resubmit
  │         └─ Is the gate NotStarted? — proceed with submission
  │
  └─ User asks about ring progression?
       └─ Run status first to check:
            ├─ Which ring is current?
            ├─ Are all gates approved for that ring?
            └─ Advise: publish if ready, or submit remaining gates
```

**Rule: Always check status before executing any mutation** — this prevents submitting duplicate gates, configuring already-complete steps, or publishing to the wrong ring.

---

## When to Ask the User for Parameters

### Always Ask (never assume)

| Parameter | Why |
|-----------|-----|
| **App name** | User's choice, cannot be derived |
| **Runtime model** (B2 or D) | Affects entire lifecycle (rings vs no rings) |
| **DesignReview description** | User must describe what changes they want to make |
| **Security/Privacy review URLs** | User must provide assessment links |
| **VirtualDirectory** (for NetworkReview) | Service-specific; "/" means no inbound access |

### Ask Only If Missing from Context

| Parameter | How to Derive |
|-----------|---------------|
| **App ID** | Check if user mentioned it earlier in conversation, or if status was already queried |
| **Ring name** | If B2 model, check status to see current ring; ask only if ambiguous |
| **ServiceTree service** | Can search via `devx configure team-service` interactively |
| **ICM team** | Populated from ServiceTree selection |
| **ADO org/project/repo** | Can discover via `devx configure repo` interactively |

### Never Ask (use defaults or derive)

| Parameter | Default |
|-----------|---------|
| **Environment** | PPE (default, no `--env` needed) |
| **Network access flags** | Default to `false`; only ask if VirtualDirectory is not "/" |
| **Feature team email** | Auto-resolved from auth token |
| **Description (basic info)** | Pre-filled from create step if using wizard |

---

## Execution Patterns

### Pattern 1: Full Onboarding (New App)

```bash
# Step 1: Authenticate
devx login

# Step 2: Create app (capture the App ID from output)
devx create "MyApp" --model B2 --description "My service" --non-interactive --format json

# Step 3: Configure all setup steps
devx configure basic-info <app-id> --description "My service" --non-interactive
devx configure runtime <app-id> --model B2 --non-interactive
devx configure repo <app-id> --org <org> --project "<project>" --repo <repo> --non-interactive
devx configure team-service <app-id> \
  --service-tree-id <guid> \
  --icm-team "TEAM\Triage" \
  --non-interactive

# Step 4: Upload design doc
devx upload-doc <app-id> --file ./design.docx

# Step 5: Verify setup complete
devx status <app-id> --format json
# → Expect: setup 5/5 complete

# Step 6: Submit gates for first ring
devx gate submit <app-id> --gate DesignReview --ring SDFV2 --description "Adding new REST API endpoints"
devx gate submit <app-id> --gate SecurityReview --ring SDFV2 --url <url>
devx gate submit <app-id> --gate PrivacyReview --ring SDFV2 --url <url>
devx gate submit <app-id> --gate NetworkReview --ring SDFV2 --virtual-directory <name>

# Step 7: Monitor and publish
devx watch <app-id>
devx publish <app-id> --ring SDFV2
devx next <app-id>
```

### Pattern 2: Check Status & Advise

```bash
devx status <app-id> --format json
```

Parse the JSON output and advise the user:
- If setup incomplete → list missing steps, offer to run them
- If gates are NotStarted → ask for URLs and submit
- If gates are Pending → inform user they're waiting for approval
- If all gates Completed → suggest publishing

### Pattern 3: Resume After Interruption

```bash
# Check where we left off
devx status <app-id> --format json

# Only submit gates that are NotStarted (skip Pending/Completed)
# For each NotStarted gate, ask user for the URL and submit
```

---

## How to Report Results

### After Creating an App

```
✅ App created successfully.
   App ID: xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx
   Name:   MyApp
   Model:  B2

   Next: Configure your app with `devx configure` or check status with `devx status <id>`.
```

### After Checking Status

Summarize in a concise table:

```
📋 App Status: MyApp (B2)
   Setup:  4/5 complete — missing: Team & Service
   Ring:   SDFV2
   Gates:  DesignReview ✅ | SecurityReview ⏳ | PrivacyReview ❌ | NetworkReview ✅

   Recommended: Submit PrivacyReview with `devx gate submit <id> --gate PrivacyReview --ring SDFV2 --url <url>`
```

### After Submitting a Gate

```
✅ Gate submitted: SecurityReview → SDFV2
   Status: Pending (waiting for approval)
   Approver: netsec@microsoft.com

   Next: Check status with `devx status <id>` or watch for approval with `devx watch <id>`.
```

### On Errors

```
❌ Failed: <error message>
   Possible cause: <interpretation>
   Suggested fix: <actionable advice>
```

Common error mapping:

| Error | Meaning | Fix |
|-------|---------|-----|
| 401 | Auth expired | Run `devx login` |
| 404 | App ID not found | Verify the GUID |
| 400 | Missing required field | Check required parameters |
| Network error | VPN not connected | Connect to corp VPN |

---

## Two IDs in the System

| ID | Description | When to Use |
|----|-------------|-------------|
| **App ID** | Application GUID, user-facing | Always use this in CLI commands |
| **Identifier** | Metagraph node GUID, internal | Never expose to user; CLI resolves internally |

If the user provides a GUID, treat it as App ID. The CLI handles the App ID → Identifier mapping.

---

## Gate Reference

| Gate | Required Input | Approver |
|------|---------------|----------|
| DesignReview | `--description` (text describing changes) | Design review board |
| SecurityReview | `--url` (TARA assessment) | Security team |
| PrivacyReview | `--url` (CELA assessment) | Privacy team |
| NetworkReview | `--virtual-directory`, `--access-*` flags | netsec / cafeddosteam |
| PerfScale | `--p50`, `--p99`, `--qps`, `--availability` | Perf review board |

**NetworkReview special rules:**
- VirtualDirectory defaults to "/" if left blank (means no inbound access)
- When VirtualDirectory is "/", skip the "accessed from external networks" question
- Access flags (`--access-internet`, `--access-azure`, `--accessed-from-external`) default to `false`

**Gate carry-forward (B2 model):**
- DesignReview and NetworkReview carry from first ring — no re-submission needed
- SecurityReview, PrivacyReview, ComplianceReview must be submitted per ring

---

## Ring Progression (B2 Model Only)

```
SDFV2 → MSIT → WW → GCCModerate → GCCHigh → DOD → Gallatin → BleuSC11 → DelosSC12 → AG08 → AG09
```

Each ring requires all gates to be Completed before publishing. After publishing, use `devx next <id>` to advance.

---

## Environment Configuration

| Environment | Default? | Notes |
|-------------|----------|-------|
| **PPE** | ✅ Yes | Pre-production, auto TLS skip |
| prod | No | Production — use with care |
| local | No | Local dev server |

**Default is PPE** — no `--env` flag needed for normal operations.

---

## Non-Interactive Mode

For agent usage, always pass `--non-interactive --format json`:

```bash
devx <command> --non-interactive --format json
```

This ensures:
- No interactive prompts (fails with clear error if required input missing)
- JSON output for reliable parsing
- Deterministic behavior

---

## Prerequisites

Before first use:
1. `az login` — authenticate Azure CLI
2. `devx login` — cache token for DevCenter API
3. VPN connected (for PPE/prod environments)

---

## Confidence & Validation

- **Confidence:** high — battle-tested through PPE E2E workflows
- **Last Validated:** 2026-05-22
- **89/89 unit tests passing**
