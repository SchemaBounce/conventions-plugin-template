# Example consumer

A small repository that uses the template. `AGENTS.md` holds hand-written text
above the conventions block, which sits between the `conventions:begin` and
`conventions:end` markers. Everything else listed in `.conventions.lock` was
written by `sync`.

Regenerate it from the template root:

    python3 scripts/conventions.py sync --repo examples/consumer --from .

Check it:

    python3 examples/consumer/.conventions/check.py
