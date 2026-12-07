Project rules above.


<!-- conventions:begin commit=898243d4889294c8f6219d4fb71fadea4f8e9c32 sha256=01e0896075de23a872f8ace4581c58c884dd983f80e3ca338f847d4e52fe6c38 -->
<!-- Generated from plugins/conventions/core.md by scripts/gen_agents_core.sh in the conventions repository. Do not edit. -->

# Team conventions: core

These rules hold in every repository that enables this plugin. The detail is in a skill: open the skill named `conventions-<name>` before you work in its area.

## Rules

1. **Write clear commit messages.** One commit does one thing. The subject says what changed; the body says why.
2. **Run the tests before you commit.** Run the tests that cover the files you changed. Do not commit a red build.
3. **Never commit secrets.** Keys, tokens and passwords belong in a secrets manager, never in code, config files or logs.
4. **Name the repository when you report branch state.** "Pushed to `api` `development`" is clear. "It's pushed" is not.

## Skills

- `conventions-writing-tests`: when to add a test and how to name it.
- `conventions-code-review-checklist`: what to check before you open a pull request.
<!-- conventions:end -->

Project text below.
