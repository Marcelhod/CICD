"""Eval-Auto: LLM-as-judge evaluation for any HTTP question-answering API.

Nothing here is specific to one service: the request body is a template, the
answer is read from a configurable field path, and the judge can be a local
Ollama model or any OpenAI-compatible endpoint.

Examples
--------
    # a FastAPI endpoint returning {"answer": "..."}
    eval-auto evaluate --api-url http://localhost:8000/api/rag/chat \
        --dataset tests.json

    # an OpenAI-shaped API returning {"choices": [{"message": {...}}]}
    eval-auto evaluate --api-url https://api.example.com/v1/chat \
        --request-template '{"model": "my-model", "messages": [{"role": "user", "content": "{question}"}]}' \
        --answer-field "choices.0.message.content" \
        --judge openai --judge-url https://api.deepseek.com/v1/chat/completions \
        --judge-model deepseek-chat --judge-key $JUDGE_KEY \
        --dataset tests.json --threshold 3.5
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import requests
import typer
from rich.console import Console
from rich.table import Table

app = typer.Typer(help="Eval-Auto: automated evaluation for question-answering APIs", add_completion=False)
console = Console()

DEFAULT_REQUEST = '{"question": "{question}"}'
DEFAULT_OLLAMA_URL = "http://localhost:11434"

JUDGE_PROMPT = """You are grading a question-answering system.

Question: {question}
Reference context (may be empty): {context}
Answer under review: {answer}

Score two things on an integer scale of 1 to 5:
- faithfulness: is every claim in the answer supported by the context? If the
  context is empty, judge whether the answer is self-consistent and specific.
- relevance: does the answer actually answer the question asked?

Return ONLY JSON, no prose:
{{"faithfulness": <1-5>, "relevance": <1-5>, "reasoning": "<one sentence>"}}"""


def resolve_path(payload: Any, path: str) -> Any:
    """Read a dotted path from nested dicts/lists, e.g. 'choices.0.message.content'."""
    current = payload
    for part in path.split("."):
        if isinstance(current, list):
            try:
                current = current[int(part)]
            except (ValueError, IndexError) as exc:
                raise typer.BadParameter(f"answer-field '{path}' does not match the response") from exc
        elif isinstance(current, dict):
            if part not in current:
                raise typer.BadParameter(f"answer-field '{path}' missing key '{part}'")
            current = current[part]
        else:
            raise typer.BadParameter(f"answer-field '{path}' cannot descend into {type(current).__name__}")
    return current


def build_body(template: str, question: str, model: str | None) -> dict:
    """Fill the request template and parse it as JSON."""
    filled = template.replace("{question}", question).replace("{model}", model or "")
    try:
        body = json.loads(filled)
    except json.JSONDecodeError as exc:
        raise typer.BadParameter(f"request-template is not valid JSON after substitution: {exc}") from exc
    if not isinstance(body, dict):
        raise typer.BadParameter("request-template must produce a JSON object")
    return body


def extract_json(text: str) -> dict:
    """Pull the first JSON object out of a model response, tolerating fences."""
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    candidate = fenced.group(1) if fenced else text
    match = re.search(r"\{.*\}", candidate, re.DOTALL)
    if not match:
        raise ValueError(f"no JSON object in judge response: {text[:200]}")
    return json.loads(match.group(0))


def ask_api(url: str, body: dict, headers: dict[str, str], answer_field: str, timeout: int) -> str:
    response = requests.post(url, json=body, headers=headers, timeout=timeout)
    if response.status_code != 200:
        raise typer.BadParameter(f"API returned {response.status_code}: {response.text[:200]}")
    try:
        payload = response.json()
    except ValueError as exc:
        raise typer.BadParameter("API response is not JSON") from exc
    value = resolve_path(payload, answer_field)
    return str(value)


def judge(
    question: str,
    context: str,
    answer: str,
    provider: str,
    judge_url: str,
    judge_model: str,
    judge_key: str | None,
    timeout: int,
) -> dict:
    prompt = JUDGE_PROMPT.format(question=question, context=context or "(none)", answer=answer)

    if provider == "ollama":
        response = requests.post(
            f"{judge_url.rstrip('/')}/api/generate",
            json={"model": judge_model, "prompt": prompt, "stream": False, "format": "json"},
            timeout=timeout,
        )
    else:
        headers = {"Content-Type": "application/json"}
        if judge_key:
            headers["Authorization"] = f"Bearer {judge_key}"
        response = requests.post(
            judge_url,
            headers=headers,
            json={
                "model": judge_model,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0,
            },
            timeout=timeout,
        )

    if response.status_code != 200:
        raise typer.BadParameter(f"judge returned {response.status_code}: {response.text[:200]}")

    raw = response.json()
    if provider == "ollama":
        text = raw.get("response", "")
    else:
        text = raw["choices"][0]["message"]["content"]

    scores = extract_json(text)
    return {
        "faithfulness": int(scores.get("faithfulness", 0)),
        "relevance": int(scores.get("relevance", 0)),
        "reasoning": str(scores.get("reasoning", "")),
    }


@app.command()
def evaluate(
    api_url: str = typer.Option(..., "--api-url", "-u", help="URL of the API under test (full endpoint)."),
    dataset: Path = typer.Option(..., "--dataset", "-d", help="JSON list of {question, context?} cases."),
    request_template: str = typer.Option(
        DEFAULT_REQUEST, "--request-template", help="JSON body template; {question} and {model} are substituted."
    ),
    answer_field: str = typer.Option("answer", "--answer-field", help="Dotted path to the answer in the response."),
    header: list[str] = typer.Option(
        [], "--header", "-H", help="Extra request header, e.g. 'Authorization: Bearer x'. Repeatable."
    ),
    model: str = typer.Option(None, "--model", "-m", help="Value for {model} in the request template."),
    judge_provider: str = typer.Option("ollama", "--judge", help="Judge backend: ollama or openai."),
    judge_url: str = typer.Option(DEFAULT_OLLAMA_URL, "--judge-url", help="Ollama base URL or OpenAI-compatible endpoint."),
    judge_model: str = typer.Option("qwen3.5:4b", "--judge-model", help="Model used as the judge."),
    judge_key: str = typer.Option(None, "--judge-key", help="API key for an OpenAI-compatible judge."),
    threshold: float = typer.Option(0.0, "--threshold", help="Exit non-zero if the mean score is below this."),
    json_out: Path = typer.Option(None, "--json", help="Write full results to this file."),
    timeout: int = typer.Option(120, "--timeout", help="Per-request timeout in seconds."),
) -> None:
    """Score a question-answering API with an LLM judge."""
    if not dataset.exists():
        console.print(f"[red]Dataset not found: {dataset}[/red]")
        raise typer.Exit(1)

    cases = json.loads(dataset.read_text(encoding="utf-8"))
    if not isinstance(cases, list) or not cases:
        console.print("[red]Dataset must be a non-empty JSON list.[/red]")
        raise typer.Exit(1)

    headers = {"Content-Type": "application/json"}
    for raw_header in header:
        if ":" in raw_header:
            name, value = raw_header.split(":", 1)
            headers[name.strip()] = value.strip()

    rows: list[dict[str, Any]] = []
    table = Table(title=f"Evaluation — {api_url}", show_lines=False)
    table.add_column("Question", overflow="fold", max_width=42)
    table.add_column("Faith.", justify="right")
    table.add_column("Rel.", justify="right")
    table.add_column("Note", overflow="fold", max_width=28)

    with console.status("Evaluating…"):
        for case in cases:
            question = case["question"]
            context = case.get("context", "")
            try:
                body = build_body(request_template, question, model)
                answer = ask_api(api_url, body, headers, answer_field, timeout)
                scores = judge(question, context, answer, judge_provider, judge_url, judge_model, judge_key, timeout)
            except (typer.BadParameter, requests.RequestException, ValueError) as exc:
                rows.append({"question": question, "error": str(exc)})
                table.add_row(question[:60], "-", "-", f"[red]{exc}[/red]")
                continue
            rows.append({"question": question, "answer": answer, **scores})
            table.add_row(question[:60], str(scores["faithfulness"]), str(scores["relevance"]), scores["reasoning"][:40])

    console.print(table)

    scored = [row for row in rows if "error" not in row]
    if not scored:
        console.print("[red]No case completed successfully.[/red]")
        raise typer.Exit(2)

    faithfulness = sum(row["faithfulness"] for row in scored) / len(scored)
    relevance = sum(row["relevance"] for row in scored) / len(scored)
    mean = (faithfulness + relevance) / 2
    console.print(
        f"\nfaithfulness {faithfulness:.2f}/5 · relevance {relevance:.2f}/5 · "
        f"mean {mean:.2f}/5 over {len(scored)}/{len(rows)} case(s)"
    )

    if json_out:
        json_out.write_text(
            json.dumps(
                {
                    "api_url": api_url,
                    "judge": {"provider": judge_provider, "model": judge_model},
                    "mean": round(mean, 3),
                    "faithfulness": round(faithfulness, 3),
                    "relevance": round(relevance, 3),
                    "rows": rows,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        console.print(f"wrote {json_out}")

    if mean < threshold:
        console.print(f"[red]mean {mean:.2f} is below the threshold {threshold:.2f}[/red]")
        raise typer.Exit(1)


@app.command()
def version() -> None:
    """Print the tool version."""
    console.print("eval-auto 0.3.0")


if __name__ == "__main__":
    app()
