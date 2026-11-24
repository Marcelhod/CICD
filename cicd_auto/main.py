import typer
from pathlib import Path
from rich.console import Console
from rich.panel import Panel
from rich.tree import Tree

app = typer.Typer(help="CICD-Auto: CI/CD Pipeline Generator")
console = Console()

TEMPLATES = {
    "python": {
        "marker": "requirements.txt",
        "docker": "FROM python:3.10-slim\nWORKDIR /app\nCOPY requirements.txt .\nRUN pip install --no-cache-dir -r requirements.txt\nCOPY . .\nCMD [\"python\", \"main.py\"]\n",
        "ci": "name: Python CI\non: [push]\njobs:\n  build:\n    runs-on: ubuntu-latest\n    steps:\n    - uses: actions/checkout@v4\n    - uses: actions/setup-python@v5\n      with: { python-version: '3.10' }\n    - run: pip install -r requirements.txt\n    - run: pytest\n"
    },
    "node": {
        "marker": "package.json",
        "docker": "FROM node:18-alpine\nWORKDIR /app\nCOPY package*.json ./\nRUN npm install\nCOPY . .\nCMD [\"node\", \"index.js\"]\n",
        "ci": "name: Node CI\non: [push]\njobs:\n  build:\n    runs-on: ubuntu-latest\n    steps:\n    - uses: actions/checkout@v4\n    - uses: actions/setup-node@v4\n      with: { node-version: '18' }\n    - run: npm install\n    - run: npm test\n"
    }
}

def detect_stack(path: Path) -> str:
    for stack, config in TEMPLATES.items():
        if (path / config["marker"]).exists():
            return stack
    return "unknown"

def write_templates(path: Path, stack: str):
    config = TEMPLATES[stack]
    
    dockerfile = path / "Dockerfile"
    if not dockerfile.exists():
        dockerfile.write_text(config["docker"])
        console.print("[green]✔ Dockerfile generated[/green]")
        
    workflows = path / ".github" / "workflows"
    workflows.mkdir(parents=True, exist_ok=True)
    ci_file = workflows / "ci.yml"
    if not ci_file.exists():
        ci_file.write_text(config["ci"])
        console.print("[green]✔ GitHub Actions generated[/green]")

@app.command()
def init(path: str = typer.Argument(".", help="Target directory")):
    target = Path(path).resolve()
    if not target.exists():
        console.print(f"[red]Directory not found: {target}[/red]")
        raise typer.Exit(1)
        
    stack = detect_stack(target)
    if stack == "unknown":
        console.print("[red]Could not detect project stack.[/red]")
        raise typer.Exit(1)
        
    console.print(Panel(f"Detected stack: [cyan]{stack}[/cyan]", title="CICD-Auto"))
    write_templates(target, stack)
    
    tree = Tree(f"[bold cyan]Pipeline Setup ({stack})[/bold cyan]")
    tree.add("💻 Code").add("GitHub Push")
    ci = tree.add("⚙️ CI").add("Install Dependencies").add("Run Tests")
    ci.add("✅ Pass")
    tree.add("🐳 CD").add("Build Docker Image")
    
    console.print(tree)

if __name__ == "__main__":
    app()