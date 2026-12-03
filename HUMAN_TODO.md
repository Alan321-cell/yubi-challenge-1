# Human Action Checklist (`HUMAN_TODO.md`)

Everything below requires your manual identity details, GitHub push, or external Docker host before the **Sunday 5:00 PM IST** cutoff.

## 1. Fill Personal Details in `SUBMISSION.md`
Replace the four `[PLACEHOLDER ...]` lines at the top of `SUBMISSION.md`:
- `Candidate Name:` Your Full Name
- `Institution & Roll Identifier:` `Your College Name | Your Roll Number`
- `GitHub Repository Link:` `https://github.com/<your-username>/<your-repo>`
- `Target Commit Hash:` Exact 7–40 character SHA of your final frozen commit (get via `git rev-parse HEAD` **after** updating `SUBMISSION.md` and committing!).

## 2. Verify Docker (Optional Locally / Automated on GitHub CI)
Docker was not installed on this Windows machine (`docker: NOT FOUND`). The `Dockerfile` is already pinned with exact tag + verified registry digest (`python:3.12.16-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64`) and `.github/workflows/ci.yml` runs `docker build` + `docker run --rm --network=none` automatically on push.
If you have Docker on another machine or WSL2, verify with:
```bash
docker build -t yubi-p1 . && docker run --rm --network=none yubi-p1
```
*(If you ever want to re-verify the base image digest manually from Docker Hub:)*
```bash
docker manifest inspect python:3.12.16-slim-bookworm
```

## 3. Read Before Live Defense
- Read `AI_LOG.md` (real bugs caught and fixed during construction).
- Read `DEFENSE_PREP.md` (25 likely Yubi platform engineering questions & answers).

## 4. Push & Freeze Before Sunday 5:00 PM IST
1. After editing `SUBMISSION.md` with your Name, Roll Number, and Repo URL:
   ```bash
   git add SUBMISSION.md
   git commit -m "Finalize candidate details in SUBMISSION.md"
   ```
2. Grab your frozen commit SHA (only **after** your final commit — updating `Target Commit Hash` inside `SUBMISSION.md` creates a new commit, so either leave `Target Commit Hash` as the parent SHA or omit self-referential hash and send the final `git rev-parse HEAD` SHA to the coordinator!):
   ```bash
   git rev-parse HEAD
   ```
3. Push to GitHub and verify the CI workflow (`.github/workflows/ci.yml`) turns green:
   ```bash
   git remote add origin https://github.com/<your-username>/<your-repo>.git
   git push -u origin main
   ```
4. **Do NOT push any commits after Sunday 5:00 PM IST.**

---

## 5. Ready-to-Copy Coordinator Message Template

```text
Subject: Yubi Engineering Campus Challenge Submission — Problem 1

Candidate Full Name: [YOUR FULL NAME]
College Name & Roll Number: [YOUR COLLEGE NAME | YOUR ROLL NUMBER]
Selected Problem Statement: Problem 1 - High-Precision Bond Pricing Engine
GitHub Repository URL: https://github.com/<your-username>/<your-repo>
Frozen Target Commit SHA: [EXACT 40-CHAR SHA FROM git rev-parse HEAD]
```
