---
name: writing-tests
description: Use when you change source code or add a feature. Add or update a test in the same change, name it for the behaviour, and run only the tests that cover what changed.
---

# Writing tests

1. Find the test file next to the code you changed. If none exists, create one.
2. Write the failing test first, run it, then make the change.
3. Name each test for a behaviour, for example `rejects_empty_name`.
4. Run only the test files that cover your change, not the whole suite.
5. In the commit body, name the tests you ran.
