# Known gaps (Issues)

The latex-jats tool is a proof of concept. It handles the core of LaTeX → JATS conversion on the sample papers, and it is meant to grow into the production system. This folder lists the real gaps we know of: LaTeX inputs or cases the tool does not cover yet, or covers only partly, and weak spots in its own checks. Each gap has its own file. A file explains how the tool behaves today, which inputs trigger the gap, what it does to the output, and whether the current sample papers are affected. A file may end with a short "Possible direction" note, but it is not a plan. A new gap gets a new file here, not an immediate plan.

| File | Gap | Sample papers affected |
|---|---|---|
| [heading-commands-defined-by-author-not-detected.md](heading-commands-defined-by-author-not-detected.md) | Author macros in the digest are found. Class-knowledge meaning is verified **when the `.cls`/`.sty` is in the archive**; absent files stay load-check only (no KOMA table). A command the digest omits is still missed. | None (author-macro case closed on the test paper; no sample uses `\addsec`) |

The 13 gaps recorded here until 27 Dec 2026 are all closed (fixed in the code and covered by tests); their files were removed on 28 Dec 2026 and stay in the git history (`git log --diff-filter=D -- Issues/`). The history of the fixes is in `REVIEW_2026-12-14.md`.
