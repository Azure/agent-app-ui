# Repository Development and Release Instructions

## Overview

This repository follows a structured workflow based on two primary branches:

- `develop` → ongoing development
- `main` → stable, released versions

This repository uses a root-level `VERSION` file and a `CHANGELOG.md` file as release metadata.

All work must follow the branching, release, versioning, and changelog rules defined below.

---

## Issue references in Copilot-created pull requests

- Write pull request titles and descriptions in English.
- When creating or updating a pull request for work associated with existing
  issues, include a dedicated `Refs` line in the pull request description.
  Use `Refs #123` for an issue in the same repository and
  `Refs Azure/agent-landing-zone#123` for a central issue from a component
  repository. Use a separate line for each issue.
- Verify the issue exists and is actually addressed by the pull request.
  Preserve valid existing references when editing the description. A mention
  only in a comment, commit message or title does not replace the `Refs` line.
- Use `Refs`, not automatic closing keywords such as `Fixes`, `Closes` or
  `Resolves`. Board sync handles completion after validated release delivery.
- If no issue is associated with the work, do not invent one, require its
  creation or add an `Issue: none` declaration. Do not copy unrelated issue
  references from another pull request.
- Before submitting or handing off a pull request, read back its description
  and confirm the applicable references are present. This is agent guidance,
  not a merge-blocking requirement for external contributors.

## Branching Strategy

### Default Behavior

Unless explicitly instructed otherwise:

- All development work MUST start from `develop`
- All new implementation work MUST be done in a feature branch
- Feature work MUST target `develop`
- Release preparation MUST target `main`

---

## Feature Development Workflow

### Branch Creation

- Always create feature branches from `develop`
- Naming convention:
  - `feature/<short-description>`

Examples:
- `feature/conversation-metadata`
- `feature/improve-chat-history`
- `feature/add-evaluation-logging`

---

### Feature Pull Requests

- Source branch: `feature/*`
- Target branch: `develop`
- Never target `main` from a feature branch

---

### Expected Flow

1. Start from `develop`
2. Create `feature/<name>`
3. Implement changes
4. Commit changes
5. Open pull request to `develop`

---

## Release Workflow

### Release Branch Creation

- Release branches MUST be created from `develop`
- Naming convention:
  - `release/x.y.z`
- Release branch names MUST NOT include the `v` prefix

Examples:
- `release/2.4.2`
- `release/2.5.0`

---

### Release Responsibilities

For an `Azure/agent-landing-zone` umbrella release, the exact candidate must pass its required CI and applicable unit, integration, quality, security, contract, and compatibility checks before the pre-release is published. The standard live Azure validation is not a pre-release publication gate. After publication, dispatch `.github/workflows/release-validation.yml` with both providers and promotion enabled. Only that workflow may promote the release to Latest, after both Bicep and Terraform pass. Component-specific publication, validation, compatibility, rollback, and human approval requirements remain in force.


When preparing a release branch, the agent MUST:

- update the root `VERSION` file
- update `CHANGELOG.md`
- ensure both are synchronized with the intended release number
- ensure the repository reflects a releasable state
- do NOT introduce unrelated feature work

---

### Release Pull Requests

- Source branch: `release/x.y.z`
- Target branch: `main`

---

### Expected Flow

1. Start from `develop`
2. Create `release/x.y.z`
3. Update `VERSION`
4. Update `CHANGELOG.md`
5. Open pull request to `main`

---

## Versioning Rules

- Follow semantic versioning: `MAJOR.MINOR.PATCH`

### Important Distinction

In this repository:

- release branch names do NOT use the `v` prefix
- the root `VERSION` file does NOT use the `v` prefix
- tags and changelog entries DO use the `v` prefix
- GitHub Release titles MUST be exactly the tag name (for example, `v2.4.2`);
  never prefix release titles with the product or service name (for example,
  do not use `Agent Landing Zone UI v2.4.2` or `agent-app-ui v2.4.2`).

Examples:

- Release branch:
  - `release/2.4.2`
- `VERSION` file:
  - `2.4.2`
- Tag:
  - `v2.4.2`
- Changelog entry:
  - `## [v2.4.2] - YYYY-MM-DD`

---

### Version Increment Guidelines

- PATCH → bug fixes and minor compatible improvements
- MINOR → backward-compatible features
- MAJOR → breaking changes

---

## VERSION File Rules

This repository contains a root-level `VERSION` file.

### Purpose

- the `VERSION` file stores the repository release number
- it is the plain semantic version number without the `v` prefix

Example:

```text
2.4.2
````

---

### Development Phase (`develop` branch)

* the `VERSION` file on `develop` represents the latest version currently present in that branch
* do NOT preemptively change the `VERSION` file on `develop` for an upcoming release unless explicitly instructed
* feature work should normally not modify `VERSION`

---

### Release Phase (`release/x.y.z` branch)

When preparing a release branch, the agent MUST:

* update the `VERSION` file to match the release number without the `v` prefix
* ensure the release branch name, `VERSION` file, changelog, and tag naming are all aligned

For release `2.4.2`:

* Branch:

  * `release/2.4.2`
* `VERSION`:

  * `2.4.2`
* Changelog:

  * `## [v2.4.2] - YYYY-MM-DD`
* Tag:

  * `v2.4.2`

---

### VERSION Safety Rules

Do NOT:

* add the `v` prefix to the `VERSION` file
* update the `VERSION` file in `develop` just to anticipate a release
* leave the `VERSION` file out of sync with the release branch number during release preparation

---

## Changelog Lifecycle Rules

The changelog follows a two-phase lifecycle:

* development phase on `develop`
* release phase on `release/x.y.z`

---

### Development Phase (`develop` branch)

* `CHANGELOG.md` MUST use an `Unreleased` section
* all new changes on `develop` MUST be added under `Unreleased`
* do NOT assign a release number in `develop`
* do NOT create future version sections in `develop`

Required format:

```md
## [Unreleased]
```

Example:

```md
## [Unreleased]

### Added
- New ui component...

### Fixed
- Fixed resource cleanup issue...
```

---

### Release Phase (`release/x.y.z` branch)

When a release branch is created from `develop`, the agent MUST:

1. convert `Unreleased` into the actual release entry
2. use the correct version with `v` prefix in the changelog
3. add the release date
4. do not keep an `Unreleased` section on the release branch or `main`
5. synchronize the changelog with the `VERSION` file

Required transformation:

From:

```md
## [Unreleased]
```

To:

```md
## [vX.Y.Z] - YYYY-MM-DD
```

Example:

```md
## [v2.4.2] - 2026-03-22

### Added
- MafLiteStrategy...

### Fixed
- Agent Service lifecycle cleanup...
```

After the release is merged, synchronize its version and changelog back to
`develop` through a separate feature pull request. Restore exactly one empty
`## [Unreleased]` section above the released entry on `develop` only. Never
copy that development section to `main`.

---

### Changelog Sections

Use when applicable:

* `Added`
* `Changed`
* `Fixed`
* `Removed`

---

### Changelog Writing Style

Entries MUST:

* be clear, technical, and descriptive
* explain what changed and why it matters
* include relevant technical context where useful
* avoid vague wording such as:

  * "minor updates"
  * "improvements"
  * "fixes"

Preferred style:

* start each item with a bold title
* follow with a detailed explanation

---

### Changelog Safety Rules

Do NOT:

* assign a release number in `develop`
* remove the `Unreleased` section from `develop`
* create multiple `Unreleased` sections
* leave the release branch without converting `Unreleased`
* mismatch release numbers across branch name, `VERSION`, changelog, and tag naming

---

## Release Synchronization Rules

When preparing a release `X.Y.Z`, the agent MUST ensure consistency across:

* release branch:

  * `release/X.Y.Z`
* `VERSION`:

  * `X.Y.Z`
* changelog:

  * `## [vX.Y.Z] - YYYY-MM-DD`
* tag:

  * `vX.Y.Z`

---

## Commit Guidelines

Use clear, structured commit messages.

Preferred format:

* `feat: add conversation metadata support`
* `fix: correct chat history persistence issue`
* `docs: update changelog for v2.4.2`
* `chore: prepare release 2.4.2`

---

## Pull Request Guidance

### Feature PRs

* From: `feature/*`
* To: `develop`

### Release PRs

* From: `release/x.y.z`
* To: `main`

PR descriptions should clearly state:

* purpose of the change
* whether it is feature work or release preparation
* target branch
* any required validation or follow-up steps

---

## Operational Rules

### Default Decision Logic

If the task involves feature or code changes:

* base on `develop`
* create `feature/*`
* target `develop`

If the task involves release preparation:

* base on `develop`
* create `release/x.y.z`
* update `VERSION`
* update `CHANGELOG.md`
* target `main`

---

## Safety Constraints

Do NOT:

* create feature branches from `main`
* open feature PRs to `main`
* mix new feature work into release branches
* assign release versions on `develop`
* update `VERSION` for future release planning on `develop` unless explicitly instructed

---

## Final Rule

If instructions are ambiguous:

* default to feature workflow using `develop`
* do not assume a release unless explicitly requested

---

## Documentation Ownership

All application user, operator, and developer manuals belong in
[`Azure/AI-Landing-Zones`, `main`, `docs/agent-landing-zone`](https://github.com/Azure/AI-Landing-Zones/tree/main/docs/agent-landing-zone),
published at https://azure.github.io/AI-Landing-Zones/agent-landing-zone/.
Keep component READMEs concise and link to that site rather than maintaining
local product guides or redirect-guide stubs.

Keep internal contributor rules, governance, security policies, ADRs, contracts,
and release metadata local. Preserve source examples and runtime assets,
including `public/`, `.chainlit/`, `chainlit.md` even when empty, and `VERSION`.
Do not treat runtime presentation files as product-manual destinations.
