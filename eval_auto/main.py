import typer
import json
import requests
from pathlib import Path
from rich.console import Console
from rich.table import Table

app = typer.Typer(help="Eval-Auto: Automated RAG Evaluation")
console = Console()

JUDGE_PROMPT = """Evaluate the following RAG output.
Context: {context}
Question: {question}
Answer: {answer}
Return JSON: {{"faithfulness": <1-5>, "relevance": <1-5>, "reasoning": "<text>"}}"""

def fetch_rag_answer(api_url: str, question: str, model: str) -> str:
    try:
        res = requests.post(f"{api_url.rstrip('/')}/api/rag/chat", 
                            json={"question": question, "model": model}, timeout=60)
        return res.json().get("answer", "")
    except Exception:
        return "API Error"

def judge_output(question: str, context: str, answer: str, model: str) -> dict:
    prompt = JUDGE_PROMPT.format(context=context, question=question, answer=answer)
    try:
        res = requests.post("http://localhost:11434/api/generate", 
                            json={"model": model, "prompt": prompt, "stream": False, "format": "json"})
        return json.loads(res.json().get("response", "{}"))
    except Exception:
        return {"faithfulness": 0, "relevance": 0}

@app.command()
def evaluate(
    api_url: str = typer.Option(..., "--api-url", "-u", help="Target RAG API URL"),
    dataset: str = typer.Option(..., "--dataset", "-d", help="Path to test dataset JSON"),
    model: str = typer.Option("qwen3.5-4b:latest", "--model", "-m", help="Model for inference")
):
    path = Path(dataset)
    if not path.exists():
        console.print("[red]Dataset not found.[/red]")
        raise typer.Exit(1)
        
    test_cases = json.loads(path.read_text())
    results = []
    
    with console.status("Running evaluation..."):
        for case in test_cases:
            q = case["question"]
            c = case.get("context", "")
            ans = fetch_rag_answer(api_url, q, model)
            scores = judge_output(q, c, ans, model)
            results.append({"q": q, "f": scores.get("faithfulness", 0), "r": scores.get("relevance", 0)})
            
    table = Table(title="RAG Evaluation Results")
    table.add_column("Question", style="cyan")
    table.add_column("Faithfulness", style="green")
    table.add_column("Relevance", style="blue")
    
    for r in results:
        table.add_row(r["q"][:50], f"{r['f']}/5", f"{r['r']}/5")
        
    console.print(table)
    
    if results:
        avg_f = sum(r["f"] for r in results) / len(results)
        avg_r = sum(r["r"] for r in results) / len(results)
        console.print(f"\nAverage Faithfulness: [green]{avg_f:.2f}/5[/green]")
        console.print(f"Average Relevance: [blue]{avg_r:.2f}/5[/blue]")

if __name__ == "__main__":
    app()