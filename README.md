# MLOps Tool Suite 🛠️

A collection of open-source CLI tools designed to automate MLOps workflows and evaluate AI systems.

## 🚀 Usage (via `uvx`)

You don't need to clone this repository. Run the tools directly from GitHub.

### 1. `cicd-auto`

Detects a project's stack, then generates a `Dockerfile` and a GitHub Actions pipeline. Files are never overwritten unless you ask.

**Supported stacks:** `pyproject.toml` (uv-managed), `requirements.txt`, `package.json`.

```bash
uvx --from git+https://github.com/Marcelhod/CICD.git cicd-auto init /path/to/your/project
```

| Flag | Effect |
|---|---|
| `--eval-command "uv run python scripts/eval.py"` | Adds an evaluation gate as a CI step |
| `--entry "uv run --no-dev my-cli serve"` | Explicit container entry point |
| `--no-docker` | Generate only the CI workflow |
| `--dry-run` | Report what would be written |
| `--force` | Overwrite existing files |

**Container entry point** is derived from the project: a console script from `[project.scripts]` if one exists, otherwise a FastAPI app at `app/main.py`, otherwise a placeholder you must edit. The tool warns when no tests are found, because the `Run tests` step fails otherwise.

```bash
# a uv project with a FastAPI app, gated on an evaluation script
uvx --from git+https://github.com/Marcelhod/CICD.git cicd-auto init . \
  --eval-command "uv run python scripts/eval.py"

# a CLI tool — no container needed
uvx --from git+https://github.com/Marcelhod/CICD.git cicd-auto init ./my-cli --no-docker
```

### 2. `eval-auto`

Scores any HTTP question-answering API with an LLM judge. Nothing is tied to a
particular service: the request body is a template, the answer is read from a
configurable field, and the judge can be local or hosted.

```bash
uvx --from git+https://github.com/Marcelhod/CICD.git eval-auto evaluate \
  --api-url http://localhost:8000/api/rag/chat \
  --dataset tests.json
```

| Flag | Meaning |
|---|---|
| `--api-url` | Full endpoint of the API under test |
| `--dataset` | JSON list of `{ "question": ..., "context": ... }` |
| `--request-template` | JSON body with `{question}` / `{model}` placeholders (default `{"question": "{question}"}`) |
| `--answer-field` | Dotted path to the answer (e.g. `answer`, `choices.0.message.content`) |
| `--header "Authorization: Bearer …"` | Extra request header, repeatable |
| `--judge ollama\|openai` | Judge backend (default `ollama`) |
| `--judge-url`, `--judge-model`, `--judge-key` | Where the judge runs and which model to use |
| `--threshold 3.5` | Exit non-zero when the mean score falls below this |
| `--json results.json` | Write full per-question results |

Any API shape works — for an OpenAI-style backend:

```bash
eval-auto evaluate \
  --api-url https://api.example.com/v1/chat/completions \
  --request-template '{"model":"my-model","messages":[{"role":"user","content":"{question}"}]}' \
  --answer-field choices.0.message.content \
  --header "Authorization: Bearer $API_KEY" \
  --dataset tests.json --threshold 3.5
```

Each question is scored 1–5 for **faithfulness** (supported by the provided
context) and **relevance** (does it answer the question). The judge is a model,
so treat the scores as a signal, not ground truth — pin the judge model if you
compare runs over time.
