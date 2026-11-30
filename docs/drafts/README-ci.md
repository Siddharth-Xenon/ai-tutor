# Draft: CI section for README.md

> Draft. Not yet merged into `README.md`.

---

## Continuous integration

Every pull request, and every push to `main`, runs one GitHub Actions job:
[`.github/workflows/ruff-pyright-importlinter-pytest.yml`](../../.github/workflows/ruff-pyright-importlinter-pytest.yml).

| Step | What it enforces |
|---|---|
| `ruff format --check` | Formatting |
| `ruff check` | Lint rules (shown as inline annotations on the PR diff) |
| `pyright` (strict) | Type safety across `app/`, `tests/`, `evals/` |
| `lint-imports` | The layer rules in [`docs/project-structure.md`](../project-structure.md) (e.g. `api/` never imports `repositories/`, `services/learning/` never imports `services/tutor/`) |
| `pytest -q` | The full test suite |

How the job is set up:

- **Same gates as local development.** The checks mirror the Claude Code hooks in `.claude/hooks/`, and the job installs into a real `.venv` (as on a dev machine) because `pyproject.toml` points pyright at it.
- **Every gate reports, every time.** Each tool is its own step and runs even if an earlier one failed (only a failed install stops the job), so one run lists every broken gate instead of making you fix them one at a time.
- **No secrets, no network models.** Tests run against the fakes in `tests/fakes/`. No API keys are set in CI, so the contract suites for the real clients (Anthropic-compatible, OpenAI, Pinecone) skip themselves.
- **Cheap to run.** pip cache keyed on `requirements*.txt`, `concurrency` cancels superseded runs on the same branch, read-only `contents` permission, 20-minute timeout. A full run takes about a minute.

### Why CI runs pytest when the local hooks don't

The local Stop hook (`.claude/hooks/check_on_stop.py`) runs ruff, pyright and import-linter before an agent session ends, but **not pytest**: that keeps every turn fast. The trade-off is that a test can go stale locally without anything complaining. CI is the backstop that runs the whole suite before anything reaches `main`.

### Example: CI caught a stale test on PR creation

The first pull request (`ai-tutor-v1` → `main`) failed CI the moment it was opened.

**What changed.** The default Tutor model in `app/core/config.py` was switched from `deepseek-v4-pro` to `deepseek-flash`. The application code read the model from `Settings`, so it was fine. Two tests weren't:

```
FAILED tests/api/test_conversations.py::test_reopened_conversation_holds_exact_blocks_and_request_metadata
       AssertionError: assert 'deepseek-flash' == 'deepseek-v4-pro'
FAILED tests/unit/test_settings_sources.py::test_env_cannot_override_configuration
       AssertionError: assert 'deepseek-flash' == 'deepseek-v4-pro'
2 failed, 167 passed in 14.64s
```

ruff, pyright and import-linter all passed. Only the `pytest` step failed, which is exactly the gap the local hooks leave open.

**Root cause.** Both tests hardcoded the model name, and the conversation test also hardcoded that model's prices to check the recorded `cost_usd`. They were asserting a *value* that happens to be configured, not the *behaviour* they meant to check (the request metadata records whichever model is configured and prices it correctly; environment variables can't override configuration).

**The fix** (commit `eef29d6`) made the tests read from the same source of truth as the app:

```python
# before
assert meta["model"] == "deepseek-v4-pro"
assert meta["cost_usd"] == pytest.approx(1.32 + 0.396 + 0.044)

# after
assert meta["model"] == settings.tutor_model
price = settings.prices[settings.tutor_model]
assert meta["cost_usd"] == pytest.approx(
    price.input + price.output / 10 + price.cache_read
)
```

```python
# before
assert settings.tutor_model == "deepseek-v4-pro"
# after
assert settings.tutor_model == Settings.model_fields["tutor_model"].default
```

**Timeline.**

1. PR opened → CI run **failed** on `pytest` (2 failed, 167 passed).
2. Fix pushed to the PR branch → CI re-ran and **passed** (~1m15s).
3. PR merged → push-to-`main` run **passed**.

**Takeaway.** Changing a configuration default should never require editing tests. Tests now assert against `Settings`, so the next model or price change is a one-line config edit.

### Running the same checks locally

```powershell
.venv\Scripts\ruff format --check .
```

```powershell
.venv\Scripts\ruff check .
```

```powershell
.venv\Scripts\pyright
```

```powershell
.venv\Scripts\lint-imports --no-cache
```

```powershell
.venv\Scripts\pytest -q
```



todo: 
1. mention that tutor theme is just used as a platform to showcase Agentic implementaions, it lacks pedagogy. 

2. highlight that focus is to make it reliable, highlight reliablity features. 

3. explain how claude was used to build this code reliably. explain claude code setup, precautions takes to make it safe. 

future work: 
1. build Gvals to test pedagogy. 
2. mention how can this be scaled to production
