"""CICD-Auto: generate a Dockerfile and CI pipeline for a project.

Detects the project's stack, then writes only what is missing.

Supported stacks:
    python-uv    pyproject.toml with a [project] table (uv-managed)
    python-pip   requirements.txt
    node         package.json

The uv Dockerfile derives its CMD from the project itself: a console script
declared in [project.scripts], otherwise a FastAPI app at app/main.py, and if
neither is found it emits a clearly marked placeholder instead of guessing.
"""

from __future__ import annotations

from pathlib import Path

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

app = typer.Typer(help="CICD-Auto: CI/CD pipeline generator", add_completion=False)
console = Console()

DOCKERFILE_UV = """# syntax=docker/dockerfile:1
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \\
    PYTHONUNBUFFERED=1 \\
    UV_COMPILE_BYTECODE=1 \\
    UV_LINK_MODE=copy

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

COPY . .

RUN useradd --create-home appuser && chown -R appuser /app
USER appuser
{EXPOSE}
CMD [{CMD}]
"""

DOCKERFILE_PIP = """FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
CMD ["python", "main.py"]
"""

DOCKERFILE_NODE = """FROM node:20-alpine
WORKDIR /app
COPY package*.json ./
RUN npm ci --omit=dev
COPY . .
CMD ["node", "index.js"]
"""

CI_UV = """name: CI

on:
  push:
    branches: [main]
  pull_request:

jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - name: Install uv
        uses: astral-sh/setup-uv@v5
        with:
          enable-cache: true
      - name: Set up Python
        run: uv python install 3.12
      - name: Install dependencies
        run: uv sync --frozen
      - name: Run tests
        run: uv run pytest{EVAL_STEP}
{EVAL_JOB}
  build:
    runs-on: ubuntu-latest
    needs: {BUILD_NEEDS}
    steps:
      - uses: actions/checkout@v4
      - name: Build image
        run: docker build -t app:ci .
"""

EVAL_STEP_UV = """
      - name: Run evaluation gate
        run: {COMMAND}"""

CI_PIP = """name: Python CI
on: [push, pull_request]
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
    - uses: actions/checkout@v4
    - uses: actions/setup-python@v5
      with: { python-version: '3.12' }
    - run: pip install -r requirements.txt
    - run: pytest
"""

CI_NODE = """name: Node CI
on: [push, pull_request]
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
    - uses: actions/checkout@v4
    - uses: actions/setup-node@v4
      with: { node-version: '20' }
    - run: npm ci
    - run: npm test
"""

PLACEHOLDER_CMD = '"sh", "-c", "echo edit the CMD in this Dockerfile for your entry point; exit 1"'


def detect_stack(path: Path) -> str | None:
    """Return the stack of the project at `path`, or None if unrecognized."""
    pyproject = path / "pyproject.toml"
    if pyproject.exists():
        text = pyproject.read_text(encoding="utf-8", errors="ignore")
        return "python-uv" if "[project]" in text else "python-pip"
    if (path / "requirements.txt").exists():
        return "python-pip"
    if (path / "package.json").exists():
        return "node"
    return None


def read_pyproject(path: Path) -> dict:
    try:
        import tomllib
    except ImportError:  # Python 3.10
        return {}
    try:
        return tomllib.loads((path / "pyproject.toml").read_text(encoding="utf-8"))
    except Exception:
        return {}


def uv_command(path: Path, entry: str | None) -> tuple[str, bool]:
    """Return (CMD JSON fragment, exposes_8000)."""
    if entry:
        return f'"sh", "-c", "{entry}"', False

    scripts = list((read_pyproject(path).get("project", {}).get("scripts") or {}).keys())
    if scripts:
        return f'"uv", "run", "--no-dev", "{scripts[0]}"', False

    if (path / "app" / "main.py").exists():
        return '"uv", "run", "--no-dev", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"', True

    return PLACEHOLDER_CMD, False


def uv_dockerfile(path: Path, entry: str | None) -> str:
    cmd, expose = uv_command(path, entry)
    expose_block = "\nEXPOSE 8000\n" if expose else ""
    return DOCKERFILE_UV.replace("{EXPOSE}", expose_block).replace("{CMD}", cmd)


def templates_for(stack: str, path: Path, eval_command: str | None, entry: str | None) -> tuple[str, str]:
    if stack == "python-uv":
        eval_step = EVAL_STEP_UV.format(COMMAND=eval_command) if eval_command else ""
        return uv_dockerfile(path, entry), CI_UV.format(EVAL_STEP=eval_step, EVAL_JOB="", BUILD_NEEDS="test")
    if stack == "python-pip":
        return DOCKERFILE_PIP, CI_PIP
    return DOCKERFILE_NODE, CI_NODE


def has_tests(path: Path) -> bool:
    if (path / "tests").is_dir():
        return True
    return any(p.name.startswith("test_") and p.suffix == ".py" for p in path.rglob("*.py"))


def write_file(path: Path, content: str, force: bool, results: list[tuple[str, str]]) -> None:
    if path.exists() and not force:
        results.append((path.as_posix(), "skipped (exists)"))
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    results.append((path.as_posix(), "written"))


@app.command()
def init(
    path: str = typer.Argument(".", help="Target directory"),
    eval_command: str = typer.Option(
        None, "--eval-command", "-e", help="Command for an evaluation gate, added as a CI step."
    ),
    entry: str = typer.Option(
        None, "--entry", help="Container entry point, e.g. 'uv run --no-dev my-cli serve'."
    ),
    no_docker: bool = typer.Option(False, "--no-docker", help="Skip the Dockerfile."),
    force: bool = typer.Option(False, "--force", "-f", help="Overwrite existing files."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Report without writing."),
) -> None:
    target = Path(path).resolve()
    if not target.exists():
        console.print(f"[red]Directory not found: {target}[/red]")
        raise typer.Exit(1)

    stack = detect_stack(target)
    if not stack:
        console.print("[red]Could not detect project stack.[/red]")
        console.print("Looked for: pyproject.toml ([project]), requirements.txt, package.json.")
        raise typer.Exit(1)

    console.print(Panel(f"Detected stack: [cyan]{stack}[/cyan]", title="CICD-Auto"))
    if eval_command:
        console.print(f"Evaluation gate: [cyan]{eval_command}[/cyan]")
    if not has_tests(target):
        console.print("[yellow]No tests found — the 'Run tests' step will fail until you add some.[/yellow]")

    dockerfile, ci = templates_for(stack, target, eval_command, entry)

    if dry_run:
        console.print("[yellow]Dry run: nothing written.[/yellow]")
        if not no_docker:
            console.print(f"would write {target / 'Dockerfile'}")
        console.print(f"would write {target / '.github' / 'workflows' / 'ci.yml'}")
        return

    results: list[tuple[str, str]] = []
    if not no_docker:
        write_file(target / "Dockerfile", dockerfile, force, results)
    write_file(target / ".github" / "workflows" / "ci.yml", ci, force, results)

    table = Table(title="Generated", show_header=True)
    table.add_column("File")
    table.add_column("Result")
    for name, status in results:
        style = "green" if status == "written" else "yellow"
        table.add_row(name, f"[{style}]{status}[/{style}]")
    console.print(table)


@app.command()
def version() -> None:
    """Print the tool version."""
    console.print("cicd-auto 0.2.0")


if __name__ == "__main__":
    app()
