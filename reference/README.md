# Reference data

Small, hand-maintained inputs that the pipeline joins against. They are versioned here so that every result can be traced back to the exact list that produced it.

## `repos.csv`

The repositories the project tracks. It becomes the repository dimension.

| Column | Meaning |
| --- | --- |
| `repo_id` | GitHub's numeric repository ID. **The join key.** GH Archive events are matched on `repo.id`, never on the name, because names change (see [ADR-0003](../docs/adr/0003-repository-identity.md)). |
| `full_name` | `owner/name` as of 2026-11-24. For display only. |
| `category` | Analysis dimension, by product type: `general_agent`, `coding_agent` or `framework`. |
| `vendor_owned` | Second analysis dimension. `true` if the project is maintained by a company that sells access to the language models the tool is built to use: a model provider (OpenAI, Anthropic, Google) or a cloud platform that resells models (AWS, Hugging Face, Vercel). Judged by who maintains the project, not by the GitHub owner name. |
| `cohort` | `main` repositories form the star-share comparison. `case_study` repositories are analysed on their own and excluded from the shares, so a single outlier cannot flatten the rest. `openclaw/openclaw` is the only `case_study`. |
| `created_at` | Repository creation date (UTC). A repository created inside the window has no events before this date; that is not missing data. |

## Selection criteria

A repository is in `repos.csv` only if it meets every criterion below. The same rules decide additions and removals.

* Has at least 5k stars on 2026-11-24.
* Is explicitly focused on agents.
* Is an agent itself or a framework for building agents, not an infrastructure component used by agents (for example, a memory layer).
* Is not archived.
* Holds its source code (repositories used only for issue tracking are excluded).