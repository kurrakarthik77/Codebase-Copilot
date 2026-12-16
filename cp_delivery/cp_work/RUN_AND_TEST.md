# Codebase Copilot — Run and Test Guide

## 1. Open the correct folder

Extract this ZIP. In VS Code, open the `cp_work` folder (the folder containing `app.py` and `requirements.txt`).

## 2. Install and start (Windows PowerShell)

Run these commands in the VS Code terminal, one at a time:

```powershell
python --version
python -m venv venv
.\venv\Scripts\python.exe -m pip install --upgrade pip
.\venv\Scripts\python.exe -m pip install -r requirements.txt
.\venv\Scripts\python.exe app.py
```

If `python` is not recognized, try `py` in the venv creation command:

```powershell
py -m venv venv
```

Then open: http://127.0.0.1:5000

Keep the terminal window open while testing.

## 3. Test the live dependency graph first

1. On the home page, click **Try Sample Repository**.
2. Wait for analysis to finish and the dashboard to open.
3. Open **Repository & Tree** in the left menu.
4. Confirm the **Dependency Graph** tab shows connected nodes and edges.
5. Click **Class & Function Graph** to test the symbol graph.

## 4. Test a public GitHub URL

Return to the home page and enter:

`https://github.com/pallets/flask`

Click **Analyze Repository** and wait for the dashboard. Then open **Repository & Tree** and inspect the dependency graph.

The GitHub test requires an internet connection. GitHub may also reject requests temporarily due to rate limits. The graph page loads `vis-network` from a CDN, so the browser also needs internet access for that library.

## 5. What success looks like

- Sample test: dashboard opens and the graph has visible nodes and connecting lines.
- GitHub test: dashboard title shows `pallets/flask`, repository metrics are populated, and the graph shows files/folders and dependency connections.

## Troubleshooting

- If PowerShell blocks activation, these instructions avoid activation by calling `venv\\Scripts\\python.exe` directly.
- If installation fails, copy the complete terminal error.
- If the graph says its renderer did not load, check internet access and refresh; `vis-network` is loaded from `unpkg.com`.
- If GitHub analysis fails, copy the exact error shown on the home page.

## Scope of prior verification

Authentication, CSRF, account separation, profile updates, password changes, repository-history persistence, hamburger navigation, and all six analysis agents are covered by `python -m unittest -v test_app.py`. Use the live steps above to verify external GitHub connectivity and visual behavior in a browser.
