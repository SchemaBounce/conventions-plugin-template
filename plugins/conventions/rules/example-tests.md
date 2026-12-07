---
description: Test files are small, named for what they check and never call the network.
scope: ["**/*_test.*", "**/*.test.*"]
always: false
---

# Test files

- Name each test for the behaviour it checks, not for the function it calls.
- One behaviour per test. Build your own fixtures; never depend on another test's state.
- A test never reaches the network or a shared database. Use a temporary directory or an in-memory fake.
