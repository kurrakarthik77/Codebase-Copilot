# CODEBASE COPILOT – AI FOR GITHUB REPOSITORIES

**Codebase Copilot** is a full-stack, automated multi-agent code analysis platform designed to inspect, understand, audit, review, document, and optimize public GitHub repositories and local software projects.

It operates with **zero paid AI APIs or external API keys** by employing transparent, deterministic Abstract Syntax Tree (AST) parsing, token pattern heuristics, and static code metrics.

---

## GitVizz-inspired Repository Exploration

The dashboard now includes six repository-exploration capabilities inspired by the public GitVizz feature showcase (implemented independently within this Flask project):

- **Graph Search & Dependency View:** searchable interactive class, method, function, file, inheritance, import and statically detectable call relationships. Select a graph node to open its source file.
- **Repository Chat:** local evidence-based Q&A that surfaces matching files and symbols. This version uses keyword matching and static analysis; it does not claim to call an LLM.
- **Code Viewer:** read-only source viewer plus text search with file and line references.
- **LLM Context Builder:** assembles selected repository files into a bounded Markdown context bundle, estimates tokens, and supports copy/download.
- **Documentation Generator:** retains the existing generated README preview and Markdown export.

**Analysis limitations:** call relationships are statically inferred and can miss dynamic dispatch, reflection, generated code and runtime behavior. Language parsing depth depends on the existing analyzer. The context builder is a file packer, not semantic embeddings or an external LLM. GitHub archive limits remain configurable with `MAX_REPO_ZIP_MB`; this is separate from GitHub's own archive/API constraints.

## 🌟 Key Features

1. **Home Landing Page**
   - Clean, modern, developer-centric interface.
   - GitHub repository URL input (supports `https://github.com/owner/repo`, `.git`, or shorthand `owner/repo`).
   - Built-in 1-Click Instant Demo Repository (test offline with no external network latency or GitHub rate limits).
   - Animated multi-agent progress stepper during scans.

2. **6 Specialized Analysis Agents**
   - 📁 **Repository Analysis Agent (`repository_agent.py`)**: Catalogs folders, files, lines of code (SLOC, blank, comments), file tree hierarchy, largest files, and programming language distributions.
   - 🧠 **Code Understanding Agent (`code_understanding_agent.py`)**: Uses Python's standard `ast` module and regex grammar to extract classes, functions, arguments, docstrings, imports, and synthesize plain-English summaries and architecture flow.
   - 🐛 **Bug Detection Agent (`bug_detection_agent.py`)**: Flags syntax errors, SQL injection vectors, hardcoded secrets/passwords/API keys, bare `except:` clauses, mutable default arguments, resource leaks, and unsafe DOM manipulations with line numbers and remediation tips.
   - 🔍 **Code Review Agent (`code_review_agent.py`)**: Computes cyclomatic complexity (> 10), detects duplicate code blocks across files, flags unused imports, checks docstring coverage, and computes a Maintainability Grade (A–F) and 0–100 Quality Score.
   - 📖 **Documentation Generation Agent (`documentation_agent.py`)**: Synthesizes project overviews, Mermaid architecture diagrams, installation guides, component references, and a full, exportable `README.md`.
   - ⚡ **Code Improvement Agent (`improvement_agent.py`)**: Formulates concrete Before & After refactoring cards for performance gains (e.g., list comprehensions, generator expressions, $O(1)$ set lookups, f-strings, and CI/CD hygiene).

3. **Analysis Dashboard & Charts**
   - **4 Live Metric Counters**: Total Files, Lines of Code, Issues Found, Functions & Classes.
   - **3 Interactive Chart.js Visualizations**:
     - 📈 **Connected Line Graph**: Code volume distribution across top files.
     - 🎯 **Bug Severity Doughnut Chart**: Critical, High, Medium, and Low severity breakdowns.
     - 📊 **Language Distribution Bar Chart**: Code lines across programming languages.
   - **Interactive File Tree & Code Inspector**: View source files with line numbers and inspect issues.
   - **One-Click Exports**: Download generated `README.md` and download full JSON audit reports.

---

## 🛡️ Security & Technical Safety

- **Safe Extraction**: Prevents directory traversal ("Zip Slip") by checking canonical path boundaries.
- **Configurable Repository Size Limits**: Defaults to a 250 MB GitHub archive download limit and 2,000 cataloged files. Set `MAX_REPO_ZIP_MB` and `MAX_FILES_EXTRACTED` to tune these limits for your machine.
- **No Code Execution**: Pure static analysis and AST parsing. Downloaded source code is never executed.
- **Graceful Error Handling**: Validates URLs, handles 404s, private repositories, and rate limits with user-friendly notices.

---

## 📁 Project Structure

```
codebase-copilot/
├── app.py                         # Flask server, routes, and GitHub repo manager
├── agents/                        # 6 Specialized Analysis Agents
│   ├── __init__.py
│   ├── repository_agent.py        # Agent 1: Repository Scanner & Tree Builder
│   ├── code_understanding_agent.py# Agent 2: AST Parser & Symbol Explainer
│   ├── bug_detection_agent.py     # Agent 3: Static Bug & Security Detector
│   ├── code_review_agent.py       # Agent 4: Complexity, Duplicates & Reviewer
│   ├── documentation_agent.py     # Agent 5: Markdown & Mermaid Doc Generator
│   └── improvement_agent.py       # Agent 6: Optimization & Modernization Plan
├── templates/
│   ├── index.html                 # Landing page & repository submission UI
│   ├── dashboard.html             # Multi-tab analysis dashboard with charts
│   ├── login.html                 # Login form
│   ├── signup.html                # Account registration form
│   ├── account_dashboard.html     # Per-user personalized dashboard
│   ├── repository_history.html    # Searchable and paginated repository history
│   └── profile.html               # Profile and password management
├── static/
│   ├── css/
│   │   └── style.css              # Custom modern dark-mode stylesheet
│   └── js/
│       └── script.js              # Client logic, Chart.js, tabs, and inspector
├── sample_repo/                   # Realistic test repository for instant testing
│   ├── app.py
│   ├── auth.py
│   ├── models.py
│   ├── utils.py
│   ├── services/
│   │   └── payment_service.py
│   ├── static/
│   │   └── main.js
│   └── requirements.txt
├── requirements.txt               # Backend dependencies (Flask, requests)
└── README.md                      # Documentation and run instructions
```

---

## 🚀 Setup & Execution Guide

### 1. Prerequisites
- Python 3.9+ (tested on Python 3.14)
- Web browser (Chrome, Edge, Firefox, Safari)

### 2. Install Dependencies
Open your terminal in the `codebase-copilot` folder:
```bash
pip install -r requirements.txt
```

Optional repository limits (defaults shown):
```bash
# Linux/macOS
export MAX_REPO_ZIP_MB=250
export MAX_FILES_EXTRACTED=2000

# Windows PowerShell
$env:MAX_REPO_ZIP_MB="250"
$env:MAX_FILES_EXTRACTED="2000"
```

### 3. Run the Application
Start the Flask development server:
```bash
python app.py
```
By default, the server runs on:
👉 **`http://localhost:5000`**

### Account security and data
- Create an account and log in before analyzing repositories. Accounts and each user's saved repository history are stored in `instance/codebase_copilot.sqlite3` (SQLite); set `DATABASE_PATH` to use another location.
- Passwords use Werkzeug's scrypt password hash. Full analysis payloads are persisted in SQLite and reloaded after a Flask restart; extracted source directories are restored when still available.
- Set a long, random `SECRET_KEY` in the environment for deployments and keep it stable between restarts. For an HTTPS deployment, also set `COOKIE_SECURE=1` so the session cookie is sent only over HTTPS.
- GitHub repository information is loaded from the public GitHub API. No GitHub token or API key is required.

Windows PowerShell example:
```powershell
$env:SECRET_KEY = "replace-with-a-long-random-secret"
$env:COOKIE_SECURE = "1" # only when serving over HTTPS
python app.py
```

Optional OpenAI repository chat:
```powershell
$env:OPENAI_API_KEY = "sk-your-server-side-api-key"
$env:OPENAI_MODEL = "gpt-4o-mini" # optional
python app.py
```
The repository chat sends repository metadata, relevant static-analysis summaries, and bounded source snippets to OpenAI. Never add the API key to templates, JavaScript, or a committed `.env` file. If `OPENAI_API_KEY` is absent, the chat returns a server configuration error instead of using fake answers.

---

## 🎬 How to Demonstrate the Project

1. **Create an account**: Navigate to `http://localhost:5000`, create an account, and log in.
2. **Instant Demo**:
   - Click the **"✨ Built-in Demo Store (Instant)"** button on the home page.
   - Observe the 6-agent loading animation as each agent runs.
   - The dashboard opens automatically displaying real metrics, graphs, and audit results!
3. **Analyze a Public GitHub Repository**:
   - Enter any public repository such as `https://github.com/pallets/flask` or `psf/requests` and click **Analyze Repository**.
4. **Explore the Dashboard**:
   - **Charts**: View the Connected Line Graph of file lines, the Bug Severity Doughnut, and Language breakdown bar chart.
   - **Repository Tree**: Expand folders and click on any file to open the Code Inspector.
   - **Code Understanding**: See plain-English explanations of functions and classes extracted via AST, then explore their relationships in the interactive graph. Use the graph mode selector to switch between all relationships, symbols, function calls, and file dependencies.
   - **Bug Detection**: Filter bugs by Critical, High, Medium, Low. Inspect exact line numbers and remediation recommendations.
   - **Code Review**: Check cyclomatic complexity hotspots and duplicate code blocks.
   - **Generated Docs**: Preview the generated README.md and click "Download README.md".
   - **Improvements**: View Before vs After code diff cards with performance gain explanations.


## GitVizz-inspired repository graph update

The Repository & Tree page now includes an interactive force-directed Repository Map:
- Folder and file nodes with containment edges
- Detected import/dependency edges where static analysis can resolve them
- Search, zoom, pan, node selection, fit-to-view, and source-file navigation
- A separate Code Understanding graph for classes, methods, functions, inheritance, and detected calls

MATLAB `.m` files are now included in code understanding with basic `classdef` and `function` declaration extraction. Static extraction is heuristic for non-Python languages; dynamic/runtime dependencies may not be visible. Binary MATLAB/Simulink `.slx` models are inventoried as files but are not parsed as source code.

To view the repository map, open the dashboard and select **Repository & Tree**. To view symbol-level relationships, select **Code Understanding**.

## Run the tests

From the project directory:
```bash
python -m unittest -v test_app.py
```

The test suite covers registration, duplicate prevention, login/logout, CSRF, private histories, saved repository deletion, project-download database exclusion, GitHub-analysis integration, and all six agents against the built-in repository. The GitHub API integration test uses a stubbed metadata/download response; perform a live repository analysis from the app to verify external GitHub connectivity.
