# MLOps Tool Suite 🛠️

A collection of open-source CLI tools designed to automate MLOps workflows and evaluate AI systems.

## 🚀 Usage (via `uvx`)

You don't need to clone this repository. Run the tools directly from GitHub.

### 1. `cicd-auto`
Automatically detects your project's language (Python/Node), generates a `Dockerfile`, and injects a GitHub Actions pipeline.

```bash
uvx --from git+https://github.com/Marcelhod/CICD.git cicd-auto init /path/to/your/project