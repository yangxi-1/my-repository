# DevX App Onboarding CLI

> CLI for onboarding Substrate applications to the M365 ecosystem.

A command-line tool that streamlines the entire M365/Substrate app onboarding lifecycle — from application creation, configuration, document upload, to ring progression and gate review submissions.

---

## Table of Contents

- [Installation](#installation)
- [Quick Start](#quick-start)
- [Authentication](#authentication)
- [Environment Configuration](#environment-configuration)
- [Global Options](#global-options)
- [Commands Reference](#commands-reference)
  - [login](#login)
  - [logout](#logout)
  - [whoami](#whoami)
  - [create](#create)
  - [list](#list)
  - [status](#status)
  - [configure basic-info](#configure-basic-info)
  - [configure runtime](#configure-runtime)
  - [configure repo](#configure-repo)
  - [configure team-service](#configure-team-service)
  - [upload-doc](#upload-doc)
  - [rings](#rings)
  - [gate submit](#gate-submit)
  - [gate perf-scale](#gate-perf-scale)
  - [gate approve](#gate-approve)
  - [gate reject](#gate-reject)
  - [publish](#publish)
  - [watch](#watch)
  - [next](#next)
  - [clone](#clone)
  - [apponboard (Wizard)](#apponboard-wizard)
- [Reviews & Approvals](#reviews--approvals)
  - [Onboarding Lifecycle](#onboarding-lifecycle)
  - [Ring Topology (B2 Model)](#ring-topology-b2-model)
  - [Gate Types](#gate-types)
  - [Ring Progression Workflow](#ring-progression-workflow)
  - [Model D vs Model B2](#model-d-vs-model-b2)
  - [Status Icons](#status-icons)
- [Usage Examples](#usage-examples)
  - [Interactive Mode](#interactive-mode)
  - [Non-Interactive Mode (CI/CD)](#non-interactive-mode-cicd)
  - [Full E2E Workflow](#full-e2e-workflow)
- [Environment Variables](#environment-variables)
- [Troubleshooting](#troubleshooting)

---

## Installation

```bash
# Clone the repository
git clone <repo-url>
cd app-onboarding-cli

# Install dependencies
npm install

# Build
npx tsc

# Link globally (makes `devx` command available)
npm link
```

After linking, the `devx` command is available globally:

```bash
devx --help
devx --version    # 0.1.0
```

---

## Quick Start

```bash
# 1. Login (uses Azure CLI credentials)
devx login --env ppe

# 2. One-stop interactive wizard (recommended for first-time users)
devx apponboard --env ppe

# Or step-by-step:
devx create "MyApp" --model B2 --description "My application" --env ppe
devx status <app-id> --env ppe
```

---

## Authentication

The CLI authenticates via **Azure CLI** credentials. Make sure you are logged in:

```bash
az login
devx login --env ppe
```

- **Auth flow:** Reuses the `az login` session (`AzureCliCredential`)
- **Tenant:** Microsoft tenant (`72f988bf-86f1-41af-91ab-2d7cd011db47`)
- **Token cache:** Stored in `~/.config/devx-app/`

| Command       | Description                          |
|---------------|--------------------------------------|
| `devx login`  | Authenticate and cache token         |
| `devx logout` | Clear cached authentication tokens   |
| `devx whoami` | Check current authentication status  |

---

## Environment Configuration

Use `--env` to quickly switch between environments without remembering URLs:

| `--env` value | Target URL                                                           | Notes                            |
|---------------|----------------------------------------------------------------------|----------------------------------|
| `local`       | `https://localhost:44391`                                            | Local dev server (default)       |
| `ppe`         | `https://substratedevcenterbackendppe.devx.trafficmanager.net`       | Pre-production; auto-disables TLS verification |
| `prod`        | `https://substratedevcenterbackend.devx.trafficmanager.net`          | Production                       |

```bash
# Using --env shortcut (recommended)
devx status <id> --env ppe

# Using explicit URL (overrides --env)
devx status <id> --api-url https://substratedevcenterbackendppe.devx.trafficmanager.net

# Using environment variable
export DEVX_API_URL=https://substratedevcenterbackendppe.devx.trafficmanager.net
devx status <id>
```

**Priority:** `--api-url` > `--env` > `DEVX_API_URL` env var > default (`local`)

---

## Global Options

These options are available on **all commands**:

| Option              | Description                                  | Default  |
|---------------------|----------------------------------------------|----------|
| `--env <env>`       | Target environment: `local`, `ppe`, `prod`   | `local`  |
| `--api-url <url>`   | Explicit API base URL (overrides `--env`)    | —        |
| `--format <format>` | Output format: `text`, `json`, `table`       | `text`   |
| `--non-interactive` | Disable prompts; fail if required input missing | `false`  |
| `--verbose`         | Show raw API request/response for debugging  | `false`  |

---

## Commands Reference

### `login`

Authenticate with Azure AD.

```bash
devx login --env ppe
```

Uses `az login` session. Run `az login` first if not already authenticated.

---

### `logout`

Clear cached authentication tokens.

```bash
devx logout
```

---

### `whoami`

Check current authentication status.

```bash
devx whoami --env ppe
```

---

### `create`

Create a new onboarding application.

```bash
devx create [name] [options]
```

| Parameter             | Type     | Required | Description                      |
|-----------------------|----------|----------|----------------------------------|
| `name`                | argument | No*      | Application display name         |
| `--model <model>`     | option   | No*      | Runtime model: `B2` or `D`       |
| `--description <text>`| option   | No*      | Application description          |
| `--scenario <text>`   | option   | No       | Application scenario tag         |

> *Required in `--non-interactive` mode; prompted interactively otherwise.

**Models:**
- **B2** — Machine-deployed (Substrate runtime), requires ring-specific gate submissions
- **D** — Azure-deployed

```bash
# Interactive
devx create --env ppe

# Non-interactive
devx create "MyApp" --model B2 --description "My Substrate app" --scenario "Messaging" --env ppe --non-interactive
```

**Output:** Returns the application `Identifier` (full GUID), which is needed for all subsequent commands.

---

### `list`

List all onboarding applications.

```bash
devx list [options]
```

| Parameter            | Type   | Required | Description             |
|----------------------|--------|----------|-------------------------|
| `--keyword <text>`   | option | No       | Filter results by keyword |

```bash
devx list --env ppe
devx list --keyword "MyApp" --env ppe --format table
```

---

### `status`

Display current onboarding status with guided next actions.

```bash
devx status <id> [options]
```

| Parameter | Type     | Required | Description                                |
|-----------|----------|----------|--------------------------------------------|
| `id`      | argument | Yes      | Application identifier (full GUID)         |

```bash
devx status 4923da4c-cb1f-4484-a38c-30ee4c457e52 --env ppe
```

Shows setup progress, ring status, gate review status, and recommended next steps.

> **Note:** The `id` must be a **full GUID** (e.g., `4923da4c-cb1f-4484-a38c-30ee4c457e52`), not a short prefix.

---

### `configure basic-info`

Configure application description and scenario.

```bash
devx configure basic-info <id> [options]
```

| Parameter             | Type     | Required           | Description                |
|-----------------------|----------|--------------------|----------------------------|
| `id`                  | argument | Yes                | Application identifier (full GUID) |
| `--description <text>`| option   | Yes (non-interactive) | Application description    |
| `--scenario <text>`   | option   | No                 | Application scenario tag   |

```bash
devx configure basic-info 4923da4c-cb1f-4484-a38c-30ee4c457e52 \
  --description "Email processing service" \
  --scenario "Messaging" \
  --env ppe --non-interactive
```

---

### `configure runtime`

Configure the runtime model.

```bash
devx configure runtime <id> [options]
```

| Parameter         | Type     | Required           | Description              |
|-------------------|----------|--------------------|--------------------------|
| `id`              | argument | Yes                | Application identifier (full GUID) |
| `--model <model>` | option   | Yes (non-interactive) | Runtime model: `B2` or `D` |

```bash
devx configure runtime 4923da4c-cb1f-4484-a38c-30ee4c457e52 \
  --model B2 --env ppe --non-interactive
```

> ⚠️ Changing the runtime model may reset ring/gate progress. Interactive mode prompts for confirmation.

---

### `configure repo`

Configure the Azure DevOps code repository.

```bash
devx configure repo <id> [options]
```

| Parameter          | Type     | Required           | Description                  |
|--------------------|----------|--------------------|------------------------------|
| `id`               | argument | Yes                | Application identifier (full GUID) |
| `--org <name>`     | option   | Yes (non-interactive) | Azure DevOps organization name |
| `--project <name>` | option   | Yes (non-interactive) | Azure DevOps project name    |
| `--repo <name>`    | option   | Yes (non-interactive) | Repository name              |

```bash
devx configure repo 4923da4c-cb1f-4484-a38c-30ee4c457e52 \
  --org o365exchange --project "O365 Core" --repo DevXApps \
  --env ppe --non-interactive
```

---

### `configure team-service`

Configure team ownership, ServiceTree mapping, and ICM oncall team.

```bash
devx configure team-service <id> [options]
```

| Parameter                  | Type   | Required           | Description                                         |
|----------------------------|--------|--------------------|-----------------------------------------------------|
| `id`                       | argument | Yes              | Application identifier (full GUID)                  |
| `--service-tree-id <guid>` | option | Yes (non-interactive) | ServiceTree service GUID                            |
| `--icm-team <name>`        | option | Yes (non-interactive) | ICM oncall team name (format: `TEAM\Triage`)        |
| `--feature-team <email>`   | option | No               | Feature team email (must be valid MS Graph identity) |

```bash
devx configure team-service 4923da4c-cb1f-4484-a38c-30ee4c457e52 \
  --service-tree-id afd06ce5-e364-44d4-bbf0-4635ad6c785c \
  --icm-team "WORKIQ\Triage" \
  --feature-team v-xiyang3@microsoft.com \
  --env ppe --non-interactive
```

> In interactive mode, the CLI provides **ServiceTree search** and **ICM team selection** with autocomplete.

---

### `upload-doc`

Upload a design document (`.docx` format).

```bash
devx upload-doc <id> [options]
```

| Parameter         | Type     | Required           | Description                       |
|-------------------|----------|--------------------|-----------------------------------|
| `id`              | argument | Yes                | Application identifier (full GUID) |
| `--file <path>`   | option   | Yes (non-interactive) | Path to `.docx` file             |
| `--title <text>`  | option   | No                 | Document title (defaults to filename) |

```bash
devx upload-doc 4923da4c-cb1f-4484-a38c-30ee4c457e52 \
  --file ./design-doc.docx --env ppe
```

> The file must be a valid OOXML `.docx` file. A progress bar is shown during upload.

---

### `rings`

Display ring topology and progression status.

```bash
devx rings <id> [options]
```

| Parameter | Type     | Required | Description                        |
|-----------|----------|----------|------------------------------------|
| `id`      | argument | Yes      | Application identifier (full GUID) |

```bash
devx rings 4923da4c-cb1f-4484-a38c-30ee4c457e52 --env ppe
```

Shows all rings (SDFV2, MSIT, WW, GCCModerate, GCCHigh, etc.) with their status and gate requirements.

**Ring statuses:**
- 🟢 **Active** — Currently deployed
- 🔵 **In Review** — Gates being evaluated
- 🔒 **Locked** — Blocked by prerequisite rings

---

### `gate submit`

Submit a review gate for approval.

```bash
devx gate submit <id> [options]
```

| Parameter                    | Type   | Required                  | Description                                  |
|------------------------------|--------|---------------------------|----------------------------------------------|
| `id`                         | argument | Yes                     | Application identifier (full GUID)           |
| `--gate <name>`              | option | Yes (single mode)         | Gate name (see gate names below)             |
| `--ring <name>`              | option | Yes (B2 model)            | Target ring name (e.g., `SDFV2`)             |
| `--url <url>`                | option | Yes (except NetworkReview) | Assessment/review document URL               |
| `--virtual-directory <path>` | option | No                        | Virtual directory path (for NetworkReview)   |
| `--access-internet`          | flag   | No                        | App accesses the internet (NetworkReview)    |
| `--access-azure`             | flag   | No                        | App accesses Azure services (NetworkReview)  |
| `--accessed-from-external`   | flag   | No                        | App is accessed externally (NetworkReview)   |
| `--batch`                    | flag   | No                        | Batch mode: pass `GateName=URL` pairs        |
| `--watch-gate`               | flag   | No                        | Poll until gate is approved                  |

**Gate names:**

| Gate Name        | Submission Type    | Notes                                    |
|------------------|--------------------|------------------------------------------|
| `DesignReview`   | DesignReview       | Requires `--url` with design doc link    |
| `SecurityReview` | TrustReview        | Requires `--url`; B2 appends `_<ring>` to name |
| `PrivacyReview`  | TrustReview        | Requires `--url`; B2 appends `_<ring>` to name |
| `NetworkReview`  | NetworkReview      | URL optional; uses `--access-*` flags    |

```bash
# Single gate submission
devx gate submit 4923da4c-... --gate DesignReview --ring SDFV2 --url https://aka.ms/design --env ppe
devx gate submit 4923da4c-... --gate SecurityReview --ring SDFV2 --url https://aka.ms/security --env ppe
devx gate submit 4923da4c-... --gate PrivacyReview --ring SDFV2 --url https://aka.ms/privacy --env ppe
devx gate submit 4923da4c-... --gate NetworkReview --ring SDFV2 --access-internet --access-azure --env ppe

# Batch submission
devx gate submit 4923da4c-... --ring SDFV2 --batch DesignReview=https://aka.ms/design SecurityReview=https://aka.ms/sec --env ppe
```

---

### `gate perf-scale`

Submit a PerfScale review request.

```bash
devx gate perf-scale <id> [options]
```

| Parameter                    | Type   | Required       | Description                        |
|------------------------------|--------|----------------|------------------------------------|
| `id`                         | argument | Yes          | Application identifier (full GUID) |
| `--ring <name>`              | option | Yes (B2 model) | Target ring name                   |
| `--estimated-rps <n>`        | option | Yes            | Estimated requests per second      |
| `--estimated-storage-gb <n>` | option | Yes            | Estimated storage in GB            |
| `--watch-gate`               | flag   | No             | Poll until approved                |

```bash
devx gate perf-scale 4923da4c-... --ring SDFV2 --estimated-rps 1000 --estimated-storage-gb 50 --env ppe
```

---

### `gate approve`

Approve a pending review gate. Used by reviewers/approvers to approve a submitted gate.

```bash
devx gate approve <id> [options]
```

| Parameter          | Type     | Required | Description                                    |
|--------------------|----------|----------|------------------------------------------------|
| `id`               | argument | Yes      | Approvable gate identifier (GUID from backend) |
| `--reason <text>`  | option   | No       | Reason for approval                            |

```bash
devx gate approve a1b2c3d4-... --reason "Design looks good" --env ppe
```

> The gate identifier is the **Approvable node GUID** assigned by the backend when a gate is submitted, not the application ID.

---

### `gate reject`

Reject a pending review gate with an optional reason.

```bash
devx gate reject <id> [options]
```

| Parameter          | Type     | Required | Description                                    |
|--------------------|----------|----------|------------------------------------------------|
| `id`               | argument | Yes      | Approvable gate identifier (GUID from backend) |
| `--reason <text>`  | option   | No       | Reason for rejection (recommended)             |

```bash
devx gate reject a1b2c3d4-... --reason "Missing threat model section" --env ppe
```

---

### `publish`

Publish (deploy) the application to a specific ring.

```bash
devx publish <id> [options]
```

| Parameter       | Type     | Required       | Description                        |
|-----------------|----------|----------------|------------------------------------|
| `id`            | argument | Yes            | Application identifier (full GUID) |
| `--ring <name>` | option   | Yes (B2 model) | Target ring name                   |
| `--watch-gate`  | flag     | No             | Poll until deployment completes    |

```bash
devx publish 4923da4c-... --ring SDFV2 --env ppe
```

> Blocks if setup is incomplete or the target ring is locked.

---

### `watch`

Auto-refresh status by polling periodically.

```bash
devx watch <id> [options]
```

| Parameter             | Type     | Required | Description                           |
|-----------------------|----------|----------|---------------------------------------|
| `id`                  | argument | Yes      | Application identifier (full GUID)    |
| `--interval <seconds>`| option   | No       | Refresh interval (default: 30, min: 10) |

```bash
devx watch 4923da4c-... --interval 15 --env ppe
```

Clears screen on each refresh. Automatically exits when status reaches `Completed`.

---

### `next`

Automatically determine and execute the next recommended action.

```bash
devx next <id> [options]
```

| Parameter    | Type     | Required | Description                        |
|--------------|----------|----------|------------------------------------|
| `id`         | argument | Yes      | Application identifier (full GUID) |
| `--dry-run`  | flag     | No       | Show the command without executing |

```bash
devx next 4923da4c-... --env ppe
devx next 4923da4c-... --dry-run --env ppe
```

> Cannot be used with `--non-interactive`.

---

### `clone`

Create a new application by cloning configuration from an existing one.

```bash
devx clone <source-id> [options]
```

| Parameter          | Type     | Required | Description                              |
|--------------------|----------|----------|------------------------------------------|
| `source-id`        | argument | Yes      | Source application identifier (full GUID) |
| `--name <text>`    | option   | Yes      | Name for the new application             |
| `--skip <steps>`   | option   | No       | Comma-separated setup steps to skip      |

```bash
devx clone 4923da4c-... --name "MyApp-v2" --env ppe
devx clone 4923da4c-... --name "MyApp-v2" --skip "RuntimeModel,BasicInfo" --env ppe
```

> Always skips `CodeRepo` and `Document` steps (must be configured separately).

---

### `apponboard` (Wizard)

**Interactive one-stop onboarding wizard** — walks through all setup steps in a single session without exiting.

```bash
devx apponboard [options]
```

No arguments required. The wizard prompts for everything interactively:

1. **Create** — App name, model, description, scenario
2. **Basic Info** — Description and scenario (pre-filled from step 1)
3. **Runtime** — Model selection (pre-filled from step 1)
4. **Repository** — ADO org, project, repo name
5. **Team & Service** — ServiceTree search → select service → ICM team selection → feature team email
6. **Upload Document** — Path to `.docx` design document

```bash
# Recommended for first-time users
devx apponboard --env ppe
```

At the end, the wizard displays the full application status and suggested next steps for gate submissions.

---

## Reviews & Approvals

### Onboarding Lifecycle

Every application goes through **4 phases** in order:

```
Setup ──► Reviews ──► Publish ──► Completed
```

| Phase       | Description                                                        | CLI commands                                      |
|-------------|--------------------------------------------------------------------|---------------------------------------------------|
| **Setup**   | Configure basic info, runtime, repo, team/service, upload document | `configure *`, `upload-doc`                       |
| **Reviews** | Submit and pass all review gates for each ring                     | `gate submit`, `gate perf-scale`, `rings`, `status` |
| **Publish** | Deploy the application to approved rings                           | `publish`                                         |
| **Completed** | All rings published, onboarding finished                         | `status` (final verification)                     |

The application transitions from **Setup → Reviews** automatically once all 5 setup steps are complete (5/5 ✅).

### Ring Topology (B2 Model)

B2 (machine-deployed) applications must progress through **11 rings** in a dependency chain. Each ring has its own set of review gates that must be cleared before the application can be published to that ring.

```
SDFV2 ──► MSIT ──► WW ──► GCCModerate ──► GCCHigh ──► DOD
                    ├──► Gallatin ──► BleuSC11 ──► DelosSC12
                    └──► AG08 ──► AG09
```

**Ring dependency rules:**
- **SDFV2** — First ring, no prerequisites. Start here.
- **MSIT** — Blocked until SDFV2 is published
- **WW** — Blocked until MSIT is published
- **GCCModerate / GCCHigh / DOD** — Sequential chain after WW
- **Gallatin / BleuSC11 / DelosSC12** — Sovereign cloud branch, unlocks after WW
- **AG08 / AG09** — Air-gapped branch, unlocks after WW

**Ring statuses:**

| Status       | Icon | Meaning                                          |
|--------------|------|--------------------------------------------------|
| `Published`  | ✅   | All gates passed, ring deployed                  |
| `InReview`   | 🔵   | Gates being evaluated, submissions accepted      |
| `Locked`     | 🔒   | Blocked by prerequisite ring(s) not yet published |

```bash
# View ring topology and progression
devx rings <id> --env ppe
```

### Gate Types

Each ring requires passing a set of **review gates** before the application can be published to that ring. Below are all gate types:

| Gate Name        | Submission Endpoint | Required Fields                                      | Description                                  |
|------------------|---------------------|------------------------------------------------------|----------------------------------------------|
| `DesignReview`   | SubmitDesignReview  | `--url` (design doc link)                            | Architecture/design review                   |
| `SecurityReview` | SubmitTrustReview   | `--url` (security assessment link)                   | Security compliance review                   |
| `PrivacyReview`  | SubmitTrustReview   | `--url` (privacy assessment link)                    | Privacy compliance review                    |
| `NetworkReview`  | SubmitNetworkReview | `--access-internet`, `--access-azure`, `--accessed-from-external` | Network access review |
| `PerfScale`      | SubmitPerfScale     | `--estimated-rps`, `--estimated-storage-gb`          | Performance and scalability review           |
| `ComplianceReview` | SubmitTrustReview | `--url` (compliance doc link)                        | General compliance review                    |

**Gate statuses:**

| Status        | Icon | Meaning                                     |
|---------------|------|----------------------------------------------|
| `NotStarted`  | ⬜   | Gate has not been submitted yet              |
| `Pending`     | ⏳   | Submitted, awaiting reviewer approval        |
| `InProgress`  | 🔄   | Review is actively being conducted           |
| `Completed`   | ✅   | Gate approved                                |

**B2 model specifics:**
- All gate submissions require `--ring <name>` (e.g., `--ring SDFV2`)
- `SecurityReview` and `PrivacyReview` are submitted as TrustReview; the backend expects the Name formatted as `SecurityReview_SDFV2` (ring postfix is appended automatically by the CLI)
- `NetworkReview` does not require `--url`; instead uses network access boolean flags
- Gates must be submitted **per ring** — passing SDFV2 gates does not carry over to MSIT

### Ring Progression Workflow

A typical B2 ring progression for SDFV2:

```
┌─────────────────────────────────────────────────────────────┐
│  Ring: SDFV2 (Status: InReview)                             │
│                                                             │
│  Gates:                                                     │
│    ⬜ DesignReview      ← devx gate submit --gate DesignReview   │
│    ⬜ SecurityReview    ← devx gate submit --gate SecurityReview  │
│    ⬜ PrivacyReview     ← devx gate submit --gate PrivacyReview   │
│    ⬜ NetworkReview     ← devx gate submit --gate NetworkReview   │
│                                                             │
│  After all gates ✅:                                        │
│    devx publish <id> --ring SDFV2                           │
│                                                             │
│  Then MSIT unlocks → repeat for MSIT gates → publish → ... │
└─────────────────────────────────────────────────────────────┘
```

**Step-by-step for one ring (e.g., SDFV2):**

```bash
# 1. Check current ring status and pending gates
devx status <id> --env ppe
devx rings <id> --env ppe

# 2. Submit each gate
devx gate submit <id> --gate DesignReview --ring SDFV2 --url https://aka.ms/my-design --env ppe
devx gate submit <id> --gate SecurityReview --ring SDFV2 --url https://aka.ms/my-security --env ppe
devx gate submit <id> --gate PrivacyReview --ring SDFV2 --url https://aka.ms/my-privacy --env ppe
devx gate submit <id> --gate NetworkReview --ring SDFV2 --access-internet --access-azure --env ppe

# 3. (If required) Submit PerfScale
devx gate perf-scale <id> --ring SDFV2 --estimated-rps 1000 --estimated-storage-gb 50 --env ppe

# 4. Monitor gate approval status
devx watch <id> --interval 30 --env ppe

# 5. Once all gates are approved, publish to the ring
devx publish <id> --ring SDFV2 --env ppe

# 6. MSIT is now unlocked — repeat steps 2-5 for MSIT
```

**Batch gate submission** (submit multiple gates at once):

```bash
devx gate submit <id> --ring SDFV2 --batch \
  DesignReview=https://aka.ms/design \
  SecurityReview=https://aka.ms/security \
  PrivacyReview=https://aka.ms/privacy \
  --env ppe
```

### Model D vs Model B2

| Aspect               | Model B2 (Machine-deployed)          | Model D (Azure-deployed)        |
|----------------------|--------------------------------------|---------------------------------|
| Ring count           | 11 rings with dependency chain       | 1 ring (`Azure`)                |
| `--ring` flag        | **Required** for gates and publish   | **Not needed**                  |
| Gate scope           | Per-ring (each ring has its own gates) | App-level (single set of gates) |
| Ring progression     | Sequential: SDFV2 → MSIT → WW → ... | No progression                  |
| Gate name format     | `SecurityReview_SDFV2` (auto-postfixed) | `SecurityReview` (plain)     |
| Publish flow         | Per-ring publish after gates pass    | Single publish after all gates  |

**Model D example:**

```bash
# No --ring needed for Model D
devx gate submit <id> --gate DesignReview --url https://aka.ms/design --env ppe
devx gate submit <id> --gate SecurityReview --url https://aka.ms/security --env ppe
devx publish <id> --env ppe
```

### Status Icons

When running `devx status` or `devx rings`, the CLI uses these visual indicators:

**Setup phase:**
```
📋 Setup Steps (3/5 complete)
  ✅ BasicInfo
  ✅ TeamAndService
  ✅ RuntimeModel
  ⬜ CodeRepo          Missing: DevOpsAccountName, DevOpsProjectName
  ⬜ Document           Missing: DesignDocumentUrl
```

**Reviews phase (B2):**
```
🔄 Ring Progression (0/11)
  🔵 SDFV2          In Review (2/4 gates)
  🔒 MSIT           Locked (blocked by: SDFV2)
  🔒 WW             Locked (blocked by: MSIT)
  ...

SDFV2 Gates:
  ✅ DesignReview         
  ✅ SecurityReview       
  ⏳ PrivacyReview        Pending review
  ⬜ NetworkReview        Not started
```

---

## Usage Examples

### Interactive Mode

```bash
# Login
devx login --env ppe

# Full wizard (easiest way)
devx apponboard --env ppe

# Or step by step with prompts
devx create --env ppe
devx configure basic-info <id> --env ppe
devx configure runtime <id> --env ppe
devx configure repo <id> --env ppe
devx configure team-service <id> --env ppe
devx upload-doc <id> --env ppe
```

### Non-Interactive Mode (CI/CD)

```bash
# Login
devx login --env ppe

# Create
devx create "MyApp" --model B2 --description "My app" --env ppe --non-interactive

# Configure all steps (use full GUID from create output)
devx configure basic-info <full-guid> --description "My app" --env ppe --non-interactive
devx configure runtime <full-guid> --model B2 --env ppe --non-interactive
devx configure repo <full-guid> --org myorg --project "MyProject" --repo MyRepo --env ppe --non-interactive
devx configure team-service <full-guid> \
  --service-tree-id <service-guid> \
  --icm-team "TEAM\Triage" \
  --feature-team alias@microsoft.com \
  --env ppe --non-interactive
devx upload-doc <full-guid> --file ./design.docx --env ppe

# Check status
devx status <full-guid> --env ppe

# Submit gates (B2 requires --ring)
devx gate submit <full-guid> --gate DesignReview --ring SDFV2 --url https://aka.ms/design --env ppe
devx gate submit <full-guid> --gate SecurityReview --ring SDFV2 --url https://aka.ms/sec --env ppe
devx gate submit <full-guid> --gate PrivacyReview --ring SDFV2 --url https://aka.ms/priv --env ppe
devx gate submit <full-guid> --gate NetworkReview --ring SDFV2 --access-internet --access-azure --env ppe
```

### Full E2E Workflow

```bash
# Setup
devx login --env ppe
devx create "ProductionApp" --model B2 --description "Production service" --env ppe --non-interactive
# → Identifier: xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx

# Configure (replace <id> with full GUID)
devx configure basic-info <id> --description "Production service" --scenario "Backend" --env ppe --non-interactive
devx configure runtime <id> --model B2 --env ppe --non-interactive
devx configure repo <id> --org o365exchange --project "O365 Core" --repo MyRepo --env ppe --non-interactive
devx configure team-service <id> --service-tree-id <svc-guid> --icm-team "TEAM\Triage" --feature-team you@microsoft.com --env ppe --non-interactive
devx upload-doc <id> --file ./design-doc.docx --env ppe

# Verify setup complete (should show 5/5)
devx status <id> --env ppe

# View ring topology
devx rings <id> --env ppe

# Submit all SDFV2 gates
devx gate submit <id> --gate DesignReview --ring SDFV2 --url https://aka.ms/design --env ppe
devx gate submit <id> --gate SecurityReview --ring SDFV2 --url https://aka.ms/security --env ppe
devx gate submit <id> --gate PrivacyReview --ring SDFV2 --url https://aka.ms/privacy --env ppe
devx gate submit <id> --gate NetworkReview --ring SDFV2 --access-internet --access-azure --env ppe

# Final status
devx status <id> --env ppe
```

---

## Environment Variables

| Variable                        | Description                                     |
|---------------------------------|-------------------------------------------------|
| `DEVX_API_URL`                  | Default API base URL (overridden by `--api-url`) |
| `AZURE_TENANT_ID`              | Override Azure AD tenant ID                      |
| `AZURE_CLIENT_ID`              | Override Azure AD client ID                      |
| `API_SCOPE`                    | Override API scope for token acquisition         |
| `AUTH_FLOW`                    | Auth flow: `az-cli`, `device-code`, `browser`    |
| `NODE_TLS_REJECT_UNAUTHORIZED` | Set to `0` to skip TLS verification (auto-set for `--env ppe`) |

---

## Troubleshooting

| Error                          | Cause                                  | Solution                                    |
|--------------------------------|----------------------------------------|---------------------------------------------|
| `ECONNREFUSED: Cannot connect` | Wrong API URL or server down           | Check `--env` or `--api-url` is correct     |
| `401 — authentication required`| Token expired or not logged in         | Run `devx login --env ppe`                  |
| `400 Bad Request — Error converting value` | Short ID used instead of full GUID | Use the complete GUID from `create` output  |
| `500 Internal Server Error`    | Backend error (check gate/ring config) | Ensure `--ring` is provided for B2 model    |
| `identity not found`           | Invalid `--feature-team` email         | Use a valid Microsoft identity email        |

---

## License

Internal Microsoft tooling — Substrate DevCenter team.
