# Skills

Two small agent skills that call the modules in this folder:

* `second-brain-remember/`: file a new, attributed, create-only note.
* `second-brain-reconcile/`: run the reconcile pass and report what is due.

Each is a folder with a `SKILL.md` (YAML front matter with `name` and
`description`, then the instructions). Copy a folder into your agent's skills
directory, set `VAULT` (and `LEXICON` for the link pass) in its environment,
and it is ready to use.

General-purpose skills such as `skill-creator` (for writing and testing your
own skills) come from Anthropic's public skills repository,
https://github.com/anthropics/skills. They are not copied here.

Treat installed skills as read-only. Change a skill in your own copy of this
repository, review the diff, then reinstall it, so the instruction your agent
follows is always the one you approved.
