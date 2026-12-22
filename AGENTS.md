# InstallTally privacy requirements

Before every commit, including amendments, generated changes and conflict resolutions, complete all of these checks.

1. Review the exact staged diff, filenames and proposed commit message locally. Inspect archives, screenshots, logs and generated files separately. Do not copy sensitive matches into chat, issues, PRs or CI logs.
2. Use invented fixtures. Reject customer exports, actual campaign names, spend, dates paired with metrics, account identities, domains, project IDs, service accounts, credentials and local paths. Renaming a real report leaves its metrics identifiable. Compare any derived fixture privately with its source and replace the entire record if there is overlap. Keep private reports out of public checkouts and CI.
3. Check both identities with `git var GIT_AUTHOR_IDENT` and `git var GIT_COMMITTER_IDENT`. Use the GitHub account's verified noreply address for new commits.
4. Run `git diff --cached --check` and `.githooks/pre-commit` from the repository root with Python 3 and Gitleaks 8.30.1 installed. Enable the hook per clone with `git config --local core.hooksPath .githooks` after inspecting existing hooks. Stop on any failure, missing tool or uncertain data origin. Fix the source, restage and repeat. Never bypass these checks.

Before publishing, review all outgoing commits including intermediate revisions. Check the target repository and visibility. Do not push old branches that could restore removed history. For a suspected prior exposure, stop and notify the owner privately with redacted evidence. A deletion commit leaves history accessible.
