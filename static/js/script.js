/* Codebase Copilot - Frontend Application Logic & Chart.js Integration */

let currentAnalysisId = null;
let codeGraphNetwork = null;
let codeGraphData = null;
let repositoryMapNetwork = null;
let repositoryMapData = null;
let repositoryGraphPayload = null;
let repositorySymbolGraph = null;
let repositoryFileTree = null;
let repositoryGraphMode = 'dependencies';
let currentAnalysisData = null;
let allFilesCache = [];
let allBugsCache = [];

// Chart instances
let locLineChart = null;
let bugPieChart = null;
let langBarChart = null;

// ================= LANDING PAGE HANDLERS =================

function quickFill(url) {
    const input = document.getElementById("repo-url-input");
    if (input) {
        input.value = url;
        input.focus();
    }
}

function dismissError() {
    const banner = document.getElementById("error-banner");
    if (banner) banner.classList.add("hidden");
}

function showError(msg) {
    const banner = document.getElementById("error-banner");
    const text = document.getElementById("error-message");
    if (banner && text) {
        text.innerText = msg;
        banner.classList.remove("hidden");
    } else {
        alert(msg);
    }
}

function csrfHeaders(headers = {}) {
    const token = document.querySelector('meta[name="csrf-token"]')?.content;
    return { ...headers, ...(token ? { "X-CSRF-Token": token } : {}) };
}

function animateLoadingSteps() {
    const stepIds = ["step-repo", "step-ast", "step-bugs", "step-review", "step-docs", "step-opt"];
    let currentStep = 0;

    const interval = setInterval(() => {
        if (currentStep < stepIds.length) {
            const el = document.getElementById(stepIds[currentStep]);
            if (el) {
                el.classList.add("active");
                if (currentStep > 0) {
                    const prev = document.getElementById(stepIds[currentStep - 1]);
                    if (prev) {
                        prev.classList.remove("active");
                        prev.classList.add("done");
                    }
                }
            }
            currentStep++;
        } else {
            clearInterval(interval);
        }
    }, 1200);

    return interval;
}

async function handleAnalyzeSubmit(event) {
    if (event) event.preventDefault();
    dismissError();

    if (document.body.dataset.authenticated !== "true") {
        window.location.href = "/login";
        return;
    }

    const input = document.getElementById("repo-url-input");
    const repoUrl = input ? input.value.trim() : "";

    if (!repoUrl) {
        showError("Please enter a valid GitHub repository URL.");
        return;
    }

    const loader = document.getElementById("loading-container");
    const btn = document.getElementById("analyze-btn");
    if (loader) loader.classList.remove("hidden");
    if (btn) btn.disabled = true;

    const timer = animateLoadingSteps();

    try {
        const resp = await fetch("/api/analyze", {
            method: "POST",
            headers: csrfHeaders({ "Content-Type": "application/json" }),
            body: JSON.stringify({ repo_url: repoUrl })
        });

        if (resp.status === 401) {
            clearInterval(timer);
            window.location.href = "/login";
            return;
        }

        const resData = await resp.json();
        clearInterval(timer);

        if (!resp.ok || resData.error) {
            if (loader) loader.classList.add("hidden");
            if (btn) btn.disabled = false;
            showError(resData.error || "Analysis failed. Please verify URL or network access.");
            return;
        }

        window.location.href = `/dashboard?id=${resData.analysis_id}`;

    } catch (err) {
        clearInterval(timer);
        if (loader) loader.classList.add("hidden");
        if (btn) btn.disabled = false;
        showError("Network error connecting to analysis server: " + err.message);
    }
}

async function runSampleDemo() {
    dismissError();
    if (document.body.dataset.authenticated !== "true") {
        window.location.href = "/login";
        return;
    }
    const loader = document.getElementById("loading-container");
    const btn = document.getElementById("analyze-btn");
    if (loader) loader.classList.remove("hidden");
    if (btn) btn.disabled = true;

    const timer = animateLoadingSteps();

    try {
        const resp = await fetch("/api/analyze-sample", {
            method: "POST",
            headers: csrfHeaders({ "Content-Type": "application/json" })
        });

        if (resp.status === 401) {
            clearInterval(timer);
            window.location.href = "/login";
            return;
        }

        const resData = await resp.json();
        clearInterval(timer);

        if (!resp.ok || resData.error) {
            if (loader) loader.classList.add("hidden");
            if (btn) btn.disabled = false;
            showError(resData.error || "Sample analysis failed.");
            return;
        }

        window.location.href = `/dashboard?id=${resData.analysis_id}`;

    } catch (err) {
        clearInterval(timer);
        if (loader) loader.classList.add("hidden");
        if (btn) btn.disabled = false;
        showError("Failed launching sample analysis: " + err.message);
    }
}

// ================= DASHBOARD INITIALIZATION =================

document.addEventListener("DOMContentLoaded", () => {
    const hamburgerButton = document.getElementById("hamburger-button");
    const hamburgerMenu = document.getElementById("hamburger-menu");
    if (hamburgerButton && hamburgerMenu) {
        const closeMenu = () => {
            hamburgerButton.classList.remove("open");
            hamburgerMenu.classList.remove("open");
            hamburgerButton.setAttribute("aria-expanded", "false");
        };
        hamburgerButton.addEventListener("click", (event) => {
            event.stopPropagation();
            const isOpen = hamburgerMenu.classList.toggle("open");
            hamburgerButton.classList.toggle("open", isOpen);
            hamburgerButton.setAttribute("aria-expanded", String(isOpen));
        });
        document.addEventListener("click", (event) => {
            if (!event.target.closest(".hamburger-wrap")) closeMenu();
        });
        document.addEventListener("keydown", (event) => {
            if (event.key === "Escape") closeMenu();
        });
        hamburgerMenu.querySelectorAll("a, button").forEach((item) => {
            item.addEventListener("click", closeMenu);
        });
    }
    if (document.body.classList.contains("dashboard-page")) {
        initDashboard();
    }
    if (document.body.classList.contains("landing-page")) {
        const searchParams = new URLSearchParams(window.location.search);
        const repoUrl = searchParams.get("analyze");
        const input = document.getElementById("repo-url-input");
        if (searchParams.get("sample") === "1") {
            runSampleDemo();
            return;
        }
        if (repoUrl && input) {
            input.value = repoUrl;
            input.focus();
        }
    }
});

async function initDashboard() {
    const urlParams = new URLSearchParams(window.location.search);
    const analysisId = urlParams.get("id");

    if (!analysisId) {
        window.location.replace("/dashboard");
        return;
    }
    currentAnalysisId = analysisId;
    try {
        const resp = await fetch(`/api/results/${encodeURIComponent(analysisId)}`);
        if (resp.status === 401) {
            window.location.replace("/login");
            return;
        }
        if (!resp.ok) {
            window.location.replace("/dashboard");
            return;
        }
        const result = await resp.json();
        renderDashboard(result.data, analysisId);
    } catch (error) {
        showError("Could not load this analysis. Please return to your dashboard and try again.");
    }
}

function renderDashboard(data, analysisId) {
    currentAnalysisData = data;
    currentAnalysisId = analysisId;

    const repo = data.repository_analysis || {};
    const understanding = data.code_understanding || {};
    const bugs = data.bug_detection || {};
    const review = data.code_review || {};
    const docs = data.documentation || {};
    const improvements = data.code_improvement || {};

    allFilesCache = repo.files || [];
    allBugsCache = bugs.issues || [];
    renderRepositoryMap(repo, understanding);
    renderRepositoryMetadata(data.github_metadata, repo, data.repo_name);

    // Header info
    document.getElementById("repo-title-header").innerText = data.repo_name || "Repository Analysis";
    document.getElementById("repo-type-tag").innerText = repo.project_type || "Software Project";

    // Top counters
    document.getElementById("stat-files").innerText = (repo.total_files || 0).toLocaleString();
    document.getElementById("stat-folders").innerText = `${repo.total_folders || 0} Folders`;
    document.getElementById("stat-loc").innerText = (repo.total_lines || 0).toLocaleString();
    document.getElementById("stat-sloc").innerText = `${(repo.total_code_lines || 0).toLocaleString()} Code Lines`;
    document.getElementById("stat-issues").innerText = (bugs.total_issues || 0).toLocaleString();
    document.getElementById("stat-critical-count").innerText = `${bugs.severity_counts?.CRITICAL || 0} Critical`;

    const totalSymbols = (understanding.total_classes_found || 0) + (understanding.total_functions_found || 0);
    document.getElementById("stat-functions").innerText = totalSymbols.toLocaleString();
    document.getElementById("stat-doc-coverage").innerText = `${review.docstring_coverage_pct || 0}% Documented`;

    // Sidebar Health Grade
    const gradeLetter = (review.maintainability_grade || "A").substring(0, 1);
    const gradeEl = document.getElementById("grade-display");
    gradeEl.innerText = gradeLetter;
    if (gradeLetter === "A") gradeEl.style.background = "#10b981";
    else if (gradeLetter === "B") gradeEl.style.background = "#3b82f6";
    else if (gradeLetter === "C") gradeEl.style.background = "#f59e0b";
    else gradeEl.style.background = "#ef4444";

    document.getElementById("quality-score-text").innerText = `${review.quality_score || 0} / 100`;
    document.getElementById("bug-count-badge").innerText = bugs.total_issues || 0;
    document.getElementById("review-grade-badge").innerText = gradeLetter;
    document.getElementById("imp-count-badge").innerText = improvements.total_improvements || 0;

    // Filter counts for bugs
    document.getElementById("filter-all-cnt").innerText = bugs.total_issues || 0;
    document.getElementById("filter-crit-cnt").innerText = bugs.severity_counts?.CRITICAL || 0;
    document.getElementById("filter-high-cnt").innerText = bugs.severity_counts?.HIGH || 0;
    document.getElementById("filter-med-cnt").innerText = bugs.severity_counts?.MEDIUM || 0;
    document.getElementById("filter-low-cnt").innerText = bugs.severity_counts?.LOW || 0;

    // Render 3 Charts
    renderCharts(repo, bugs);

    // Tab 1: Overview
    renderOverview(repo, understanding);

    // Tab 2: Repo Tree & Files
    renderRepoTree(repo);

    // Tab 3: Code Understanding
    renderUnderstanding(understanding);

    // Tab 4: Bug Detection
    renderBugs(allBugsCache);

    // Tab 5: Code Review
    renderReview(review);

    // Tab 6: Generated Docs
    document.getElementById("readme-preview-content").innerText = docs.readme_markdown || "# Documentation Unavailable";

    // Tab 7: Improvements
    renderImprovements(improvements);
}

function renderRepositoryMetadata(metadata, repo, repoName) {
    const grid = document.getElementById("repository-info-grid");
    const link = document.getElementById("repository-info-link");
    if (!grid) return;
    grid.replaceChildren();

    if (!metadata) {
        const notice = document.createElement("p");
        notice.className = "repository-info-empty";
        notice.textContent = "GitHub API metadata is not available for this built-in sample. File and code-line counts below come from the repository analysis engine.";
        grid.appendChild(notice);
        [
            ["Repository Name", repoName || "Not available"],
            ["Total Files", repo.total_files],
            ["Total Folders", repo.total_folders],
            ["Total Lines of Code", repo.total_code_lines],
        ].forEach(([label, value]) => appendRepositoryInfo(grid, label, value));
        return;
    }

    const infoUrl = metadata.url;
    if (link && infoUrl && /^https:\/\/github\.com\/[^/]+\/[^/]+\/?$/i.test(infoUrl)) {
        link.href = infoUrl;
        link.classList.remove("hidden");
    } else if (link) {
        link.classList.add("hidden");
    }
    const languages = metadata.languages
        ? Object.keys(metadata.languages).join(", ") || "Not available"
        : (repo.languages || []).map(item => item.language).join(", ") || "Not available";
    const values = [
        ["Repository Name", metadata.name],
        ["Repository Owner", metadata.owner],
        ["GitHub Repository URL", infoUrl],
        ["Repository Description", metadata.description || "No description provided"],
        ["Primary Programming Language", metadata.primary_language],
        ["All Detected Languages", languages],
        ["Total Stars", metadata.stars],
        ["Total Forks", metadata.forks],
        ["Open Issues", metadata.open_issues],
        ["Default Branch", metadata.default_branch],
        ["Total Files", metadata.total_files],
        ["Total Folders", metadata.total_folders],
        ["Total Lines of Code", metadata.total_lines_of_code],
        ["Total Commits", metadata.total_commits],
        ["Repository Last Updated", formatRepositoryDate(metadata.updated_at)],
        ["Repository Created", formatRepositoryDate(metadata.created_at)],
    ];
    values.forEach(([label, value]) => appendRepositoryInfo(grid, label, value));
}

function appendRepositoryInfo(grid, label, value) {
    const item = document.createElement("div");
    item.className = "repository-info-item";
    const title = document.createElement("span");
    title.textContent = label;
    const content = document.createElement("strong");
    if (label === "GitHub Repository URL" && value) {
        const anchor = document.createElement("a");
        anchor.href = value;
        anchor.target = "_blank";
        anchor.rel = "noopener noreferrer";
        anchor.textContent = value;
        content.appendChild(anchor);
    } else {
        content.textContent = value === null || value === undefined || value === ""
            ? "Not available"
            : typeof value === "number" ? value.toLocaleString() : String(value);
    }
    item.append(title, content);
    grid.appendChild(item);
}

function formatRepositoryDate(value) {
    if (!value) return null;
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? null : date.toLocaleDateString(undefined, {
        year: "numeric", month: "short", day: "numeric"
    });
}

// ================= CHARTS =================

function renderCharts(repo, bugs) {
    // 1. Connected Line Chart: Top Files by LOC
    const topFiles = (repo.largest_files || []).slice(0, 8);
    const lineLabels = topFiles.map(f => f.name.length > 14 ? f.name.slice(0, 12) + "..." : f.name);
    const lineData = topFiles.map(f => f.lines);

    const ctxLine = document.getElementById("lineChartLOC").getContext("2d");
    if (locLineChart) locLineChart.destroy();
    locLineChart = new Chart(ctxLine, {
        type: "line",
        data: {
            labels: lineLabels,
            datasets: [{
                label: "Lines of Code (LOC)",
                data: lineData,
                borderColor: "#3b82f6",
                backgroundColor: "rgba(59, 130, 246, 0.15)",
                fill: true,
                tension: 0.35,
                pointBackgroundColor: "#60a5fa",
                pointBorderColor: "#ffffff",
                pointRadius: 5
            }]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
                legend: { display: false }
            },
            scales: {
                x: {
                    grid: { color: "rgba(255, 255, 255, 0.05)" },
                    ticks: { color: "#94a3b8", font: { size: 10 } }
                },
                y: {
                    grid: { color: "rgba(255, 255, 255, 0.05)" },
                    ticks: { color: "#94a3b8" }
                }
            }
        }
    });

    // 2. Bug Severity Doughnut / Pie Chart
    const counts = bugs.severity_counts || { CRITICAL: 0, HIGH: 0, MEDIUM: 0, LOW: 0 };
    const ctxPie = document.getElementById("pieChartBugs").getContext("2d");
    if (bugPieChart) bugPieChart.destroy();
    bugPieChart = new Chart(ctxPie, {
        type: "doughnut",
        data: {
            labels: ["Critical", "High", "Medium", "Low"],
            datasets: [{
                data: [counts.CRITICAL || 0, counts.HIGH || 0, counts.MEDIUM || 0, counts.LOW || 0],
                backgroundColor: ["#ef4444", "#ea580c", "#f59e0b", "#3b82f6"],
                borderColor: "#111827",
                borderWidth: 2
            }]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
                legend: {
                    position: "right",
                    labels: { color: "#cbd5e1", font: { size: 11 }, boxWidth: 12 }
                }
            }
        }
    });

    // 3. File Type & Language Bar Chart
    const languages = (repo.languages || []).slice(0, 6);
    const barLabels = languages.map(l => l.language);
    const barData = languages.map(l => l.lines);

    const ctxBar = document.getElementById("barChartLanguages").getContext("2d");
    if (langBarChart) langBarChart.destroy();
    langBarChart = new Chart(ctxBar, {
        type: "bar",
        data: {
            labels: barLabels,
            datasets: [{
                label: "Lines",
                data: barData,
                backgroundColor: [
                    "#3b82f6", "#8b5cf6", "#10b981", "#f59e0b", "#ec4899", "#06b6d4"
                ],
                borderRadius: 4
            }]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
                legend: { display: false }
            },
            scales: {
                x: {
                    grid: { display: false },
                    ticks: { color: "#94a3b8", font: { size: 10 } }
                },
                y: {
                    grid: { color: "rgba(255, 255, 255, 0.05)" },
                    ticks: { color: "#94a3b8" }
                }
            }
        }
    });
}

// ================= TAB RENDERING =================

function renderOverview(repo, understanding) {
    const arch = understanding.architecture_overview || {};
    const archSummary = arch.summary || "Identified modular application structure.";
    document.getElementById("overview-arch-text").innerText = archSummary;

    // Config tags
    const tagsContainer = document.getElementById("config-markers-tags");
    tagsContainer.innerHTML = "";
    (repo.config_markers || []).forEach(marker => {
        const span = document.createElement("span");
        span.className = "tech-tag";
        span.innerText = `⚙️ ${marker}`;
        tagsContainer.appendChild(span);
    });

    // Largest files table
    const tbody = document.getElementById("largest-files-tbody");
    tbody.innerHTML = "";
    (repo.largest_files || []).forEach(f => {
        const tr = document.createElement("tr");
        tr.innerHTML = `
            <td><code>${f.path}</code></td>
            <td><span class="tech-tag">${f.language}</span></td>
            <td><strong>${f.lines.toLocaleString()}</strong></td>
            <td><button class="btn btn-outline-sm" onclick="inspectFile('${f.path}')">Inspect</button></td>
        `;
        tbody.appendChild(tr);
    });
}

function renderRepoTree(repo) {
    document.getElementById("file-catalog-count").innerText = (repo.files || []).length;
    const treeRoot = document.getElementById("tree-view-root");
    treeRoot.innerHTML = "";

    function buildNodeHtml(node) {
        const ul = document.createElement("ul");
        if (node.children) {
            node.children.forEach(child => {
                const li = document.createElement("li");
                li.className = "tree-item";
                if (child.type === "folder") {
                    li.innerHTML = `<span class="tree-folder">📁 ${child.name}/</span>`;
                    li.appendChild(buildNodeHtml(child));
                } else {
                    li.innerHTML = `<span class="tree-file" onclick="inspectFile('${child.path}')">📄 ${child.name} <small>(${child.lines} LOC)</small></span>`;
                }
                ul.appendChild(li);
            });
        }
        return ul;
    }

    if (repo.file_tree) {
        treeRoot.appendChild(buildNodeHtml(repo.file_tree));
    }

    // Populate all files table
    populateFilesTable(allFilesCache);
}

function populateFilesTable(files) {
    const tbody = document.getElementById("all-files-tbody");
    tbody.innerHTML = "";
    files.forEach(f => {
        const sizeKb = (f.size_bytes / 1024).toFixed(1);
        const tr = document.createElement("tr");
        tr.innerHTML = `
            <td><code>${f.path}</code></td>
            <td><span class="tech-tag">${f.language}</span></td>
            <td>${sizeKb} KB</td>
            <td>${f.lines}</td>
            <td><button class="btn btn-outline-sm" onclick="inspectFile('${f.path}')">View</button></td>
        `;
        tbody.appendChild(tr);
    });
}

function filterFileList() {
    const query = document.getElementById("file-search-input").value.toLowerCase();
    const filtered = allFilesCache.filter(f => f.path.toLowerCase().includes(query) || f.name.toLowerCase().includes(query));
    populateFilesTable(filtered);
}


function renderRepositoryMap(repo, understanding) {
    repositoryGraphPayload = repo.dependency_graph || { nodes: [], edges: [] };
    repositorySymbolGraph = understanding.graph || { nodes: [], edges: [] };
    repositoryFileTree = repo.file_tree || null;
    repositoryGraphMode = "dependencies";
    renderRepositoryStructureTree(repositoryFileTree, repo.repo_name || currentAnalysisData?.repo_name || "Repository");
    drawRepositoryGraph();
}
function renderRepositoryStructureTree(tree, repoLabel) {
    const host = document.getElementById("repository-structure-tree");
    if (!host) return;
    if (!tree) { host.textContent = "Repository tree data is unavailable."; return; }
    host.innerHTML = "";
    const root = document.createElement("ul");
    root.className = "repo-tree-list";
    const rootItem = document.createElement("li");
    rootItem.className = "repo-tree-root";
    const rootButton = document.createElement("button");
    rootButton.className = "repo-tree-node folder";
    rootButton.innerHTML = `<span>📁</span><strong></strong>`;
    rootButton.querySelector("strong").textContent = repoLabel.split("/").pop() || "repository";
    rootButton.onclick = () => focusRepositoryRoot();
    rootItem.appendChild(rootButton);
    const children = document.createElement("ul");
    children.className = "repo-tree-list";
    (tree.children || []).forEach(child => children.appendChild(buildRepositoryTreeItem(child)));
    rootItem.appendChild(children);
    root.appendChild(rootItem);
    host.appendChild(root);
}
function buildRepositoryTreeItem(item) {
    const li = document.createElement("li");
    const isFolder = item.type === "folder";
    const button = document.createElement("button");
    button.className = "repo-tree-node " + (isFolder ? "folder" : "file");
    const icon = document.createElement("span");
    icon.textContent = isFolder ? "📁" : "📄";
    const label = document.createElement("span");
    label.textContent = item.name + (isFolder ? "/" : "");
    button.append(icon, label);
    if (!isFolder && item.path) {
        button.title = `${item.path} · ${item.language || "File"} · ${item.lines || 0} lines`;
        button.onclick = () => {
            highlightRepositoryNode("file:" + item.path);
            if (typeof inspectFile === "function") inspectFile(item.path);
        };
    } else if (isFolder) {
        button.onclick = () => {
            const childList = li.querySelector(":scope > ul");
            if (childList) childList.hidden = !childList.hidden;
            button.classList.toggle("collapsed", childList?.hidden);
        };
    }
    li.appendChild(button);
    if (isFolder && item.children?.length) {
        const ul = document.createElement("ul");
        ul.className = "repo-tree-list";
        item.children.forEach(child => ul.appendChild(buildRepositoryTreeItem(child)));
        li.appendChild(ul);
    }
    return li;
}
function switchRepositoryGraph(mode, button) {
    repositoryGraphMode = mode;
    document.querySelectorAll(".repo-graph-tab").forEach(el => el.classList.toggle("active", el === button));
    drawRepositoryGraph();
}
function drawRepositoryGraph() {
    const container = document.getElementById("repository-dependency-graph");
    if (!container) return;
    const payload = repositoryGraphMode === "symbols" ? repositorySymbolGraph : repositoryGraphPayload;
    let nodes = (payload?.nodes || []).map(n => ({...n}));
    let edges = (payload?.edges || []).map(e => ({...e}));
    if (!nodes.length) {
        container.innerHTML = "<div class='graph-empty-state'>No graph data was generated for this repository.</div>";
        updateRepositoryGraphInsights([], []);
        return;
    }
    // Add an explicit repository root and connect top-level items for the overview layout.
    if (repositoryGraphMode === "dependencies") {
        const rootId = "repository-root";
        const rootLabel = (currentAnalysisData?.repo_name || "repository").split("/").pop();
        nodes.unshift({id:rootId,label:rootLabel,title:rootLabel,type:"repository",path:""});
        const childIds = new Set(edges.filter(e => e.kind === "contains").map(e => e.to));
        const connectedFrom = new Set(edges.map(e => e.from));
        const hasParent = new Set(edges.filter(e => e.kind === "contains").map(e => e.to));
        nodes.slice(1).filter(n => (n.type === "folder" || n.type === "file") && !hasParent.has(n.id))
            .forEach(n => edges.push({from:rootId,to:n.id,label:"contains",kind:"contains",arrows:"to"}));
    }
    repositoryMapData = {nodes,edges};
    if (!window.vis?.Network) {
        container.innerHTML = "<div class='graph-empty-state'>Graph renderer did not load. Check your internet connection and refresh.</div>";
        return;
    }
    if (repositoryMapNetwork) repositoryMapNetwork.destroy();
    container.innerHTML = "";
    const palette = {
        repository:{background:"#6d28d9",border:"#c4b5fd"},
        folder:{background:"#174ea6",border:"#60a5fa"},
        file:{background:"#075985",border:"#7dd3fc"},
        class:{background:"#6b21a8",border:"#d8b4fe"},
        function:{background:"#047857",border:"#6ee7b7"},
        method:{background:"#0f766e",border:"#99f6e4"},
        module:{background:"#a16207",border:"#fde68a"}
    };
    const visNodes = nodes.map(n => {
        const kind = n.type || n.group || "file";
        const color = palette[kind] || palette.file;
        const isBox = ["repository","folder","class","module"].includes(kind);
        return {
            ...n, label:n.label || n.path || n.id, shape:isBox ? "box" : "dot",
            margin:isBox ? 10 : 6, size:kind==="repository"?34:kind==="folder"?23:kind==="class"?19:kind==="function"||kind==="method"?13:11,
            color:{background:color.background,border:color.border,highlight:{background:color.background,border:"#ffffff"}},
            borderWidth:kind==="repository"?4:2,
            font:{color:"#e5eefc",size:kind==="repository"?18:13,face:"Inter, Arial",bold:kind==="repository"}
        };
    });
    const visEdges = edges.map(e => ({
        ...e, color:{color:["imports","calls","inherits","depends"].includes(e.kind)?"#38bdf8":"#64748b",opacity:.88},
        width:["imports","calls","inherits","depends"].includes(e.kind)?2.2:1.2,
        dashes:["calls","inherits"].includes(e.kind), smooth:{type:"dynamic"},
        arrows:{to:{enabled:true,scaleFactor:.45}}
    }));
    repositoryMapNetwork = new vis.Network(container,
        {nodes:new vis.DataSet(visNodes),edges:new vis.DataSet(visEdges)},
        {autoResize:true,layout:{improvedLayout:true},interaction:{hover:true,navigationButtons:true,keyboard:true,multiselect:true,dragNodes:true,zoomView:true},
         physics:{enabled:true,stabilization:{iterations:300},barnesHut:{gravitationalConstant:-8500,springLength:125,springConstant:.025,damping:.18}},
         nodes:{shapeProperties:{borderRadius:8}},edges:{selectionWidth:2,hoverWidth:1.5}});
    repositoryMapNetwork.on("click",params => {
        const id=params.nodes[0]; if(!id)return;
        const node=nodes.find(n=>n.id===id); const detail=document.getElementById("repository-map-details");
        if(detail&&node){
            const kind=node.type||node.group||"node";
            detail.textContent=`${kind.toUpperCase()} · ${node.path||node.file||node.title||node.label}${node.line?` · line ${node.line}`:""}${node.language?` · ${node.language}`:""}`;
            if((node.path || node.file) && (kind==="file" || kind==="function" || kind==="method") && typeof inspectFile==="function"){
                const button=document.createElement("button"); button.className="btn btn-outline-sm";
                button.textContent="Open source file"; button.onclick=()=>inspectFile(node.path || node.file); detail.appendChild(button);
            }
        }
    });
    updateRepositoryGraphInsights(nodes,edges);
    setTimeout(()=>repositoryMapNetwork?.fit({animation:{duration:500,easingFunction:"easeInOutQuad"}}),120);
}
function updateRepositoryGraphInsights(nodes, edges) {
    const set=(id,value)=>{const el=document.getElementById(id);if(el)el.textContent=value;};
    set("repo-graph-node-count",nodes.length.toLocaleString());
    set("repo-graph-edge-count",edges.length.toLocaleString());
    const adj=new Map(nodes.map(n=>[n.id,new Set()]));
    edges.forEach(e=>{adj.get(e.from)?.add(e.to);adj.get(e.to)?.add(e.from);});
    let components=0; const visited=new Set();
    for(const n of nodes){if(visited.has(n.id))continue;components++;const stack=[n.id];visited.add(n.id);while(stack.length){const id=stack.pop();for(const next of (adj.get(id)||[])){if(!visited.has(next)){visited.add(next);stack.push(next);}}}}
    set("repo-graph-component-count",components.toLocaleString());
    const degree=nodes.map(n=>({n,d:(adj.get(n.id)||new Set()).size})).sort((a,b)=>b.d-a.d);
    set("repo-graph-connected",degree[0]?.n.label || "—");
    const incoming=new Map(nodes.map(n=>[n.id,0]));
    edges.forEach(e=>incoming.set(e.to,(incoming.get(e.to)||0)+1));
    const most=nodes.map(n=>({n,d:incoming.get(n.id)||0})).sort((a,b)=>b.d-a.d)[0];
    set("repo-graph-dependent",most?.n.label || "—");
}
function highlightRepositoryNode(id) {
    if (!repositoryMapNetwork || !repositoryMapData?.nodes.some(n=>n.id===id)) return;
    repositoryMapNetwork.selectNodes([id]);
    repositoryMapNetwork.focus(id,{scale:1.25,animation:{duration:400}});
}
function focusRepositoryRoot() {
    if (!repositoryMapNetwork) return;
    const root = repositoryMapData?.nodes.find(n=>n.type==="repository");
    if(root) repositoryMapNetwork.focus(root.id,{scale:1.1,animation:true});
    else repositoryMapNetwork.fit({animation:true});
}

function searchRepositoryMap() {
    if (!repositoryMapNetwork || !repositoryMapData) return;
    const q=(document.getElementById("repository-map-search")?.value||"").trim().toLowerCase();
    if(!q){repositoryMapNetwork.unselectAll();return;}
    const match=repositoryMapData.nodes.find(n=>(n.label||"").toLowerCase().includes(q)||(n.path||n.file||"").toLowerCase().includes(q));
    if(match){repositoryMapNetwork.selectNodes([match.id]);repositoryMapNetwork.focus(match.id,{scale:1.3,animation:{duration:450}});}
}
function resetRepositoryMap() {
    const search = document.getElementById("repository-map-search");
    if (search) search.value = "";
    if (repositoryMapNetwork) { repositoryMapNetwork.unselectAll(); repositoryMapNetwork.fit({ animation: true }); }
}

function renderUnderstanding(understanding) {
    const summariesList = document.getElementById("file-summaries-list");
    summariesList.innerHTML = "";

    (understanding.files || []).forEach(f => {
        const div = document.createElement("div");
        div.className = "stacked-item";
        div.innerHTML = `
            <div class="stacked-title">
                <span>📄 <code>${f.path}</code></span>
                <span class="tech-tag">${f.language}</span>
            </div>
            <p class="stacked-desc">${f.summary || "Source code module."}</p>
        `;
        summariesList.appendChild(div);
    });

    renderASTSymbols("all", understanding);
    renderCodeRelationshipGraph(understanding.graph || { nodes: [], edges: [] });
}

function renderCodeRelationshipGraph(graph) {
    const container = document.getElementById("code-relationship-graph");
    if (!container) return;
    codeGraphData = graph || { nodes: [], edges: [] };
    if (!window.vis || !vis.Network) {
        container.innerHTML = "<div class='graph-empty-state'>Graph library could not load. Check your internet connection and refresh.</div>";
        return;
    }
    if (!codeGraphData.nodes.length) {
        container.innerHTML = "<div class='graph-empty-state'>No classes or functions were detected in the scanned source files.</div>";
        return;
    }
    updateCodeGraph();
}

function updateCodeGraph() {
    const container = document.getElementById("code-relationship-graph");
    if (!container || !codeGraphData || !window.vis) return;
    const mode = document.getElementById("code-graph-mode")?.value || "all";
    let nodes = codeGraphData.nodes || [];
    let edges = codeGraphData.edges || [];
    if (mode === "symbols") {
        nodes = nodes.filter(n => n.type !== "file");
        const ids = new Set(nodes.map(n => n.id));
        edges = edges.filter(e => ids.has(e.from) && ids.has(e.to) && e.kind !== "imports");
    } else if (mode === "calls") {
        nodes = nodes.filter(n => n.type !== "file");
        const ids = new Set(nodes.map(n => n.id));
        edges = edges.filter(e => e.kind === "calls" && ids.has(e.from) && ids.has(e.to));
    } else if (mode === "modules") {
        nodes = nodes.filter(n => n.type === "file");
        const ids = new Set(nodes.map(n => n.id));
        edges = edges.filter(e => e.kind === "imports" && ids.has(e.from) && ids.has(e.to));
    }
    if (!nodes.length) {
        container.innerHTML = `<div class="graph-empty-state">No ${mode === "calls" ? "statically detectable function-call" : "matching"} relationships found in this repository.</div>`;
        if (codeGraphNetwork) { codeGraphNetwork.destroy(); codeGraphNetwork = null; }
        return;
    }
    const palette = {
        class: { background: "#7c3aed", border: "#a78bfa" },
        method: { background: "#0f766e", border: "#5eead4" },
        function: { background: "#1d4ed8", border: "#93c5fd" },
        file: { background: "#475569", border: "#94a3b8" }
    };
    const visNodes = nodes.map(n => ({
        ...n, shape: n.type === "file" ? "box" : "dot",
        size: n.type === "class" ? 23 : n.type === "file" ? 18 : 15,
        color: { ...palette[n.type], highlight: { background: "#f59e0b", border: "#fcd34d" } },
        font: { color: "#e2e8f0", size: 13, face: "Arial" }, borderWidth: 2
    }));
    const visEdges = edges.map(e => ({
        ...e, color: { color: e.kind === "calls" ? "#38bdf8" : e.kind === "inherits" ? "#c084fc" : e.kind === "imports" ? "#64748b" : "#475569", opacity: 0.85 },
        font: { color: "#94a3b8", size: 10, strokeWidth: 0 }, smooth: { type: "dynamic" }, width: e.kind === "calls" ? 2 : 1
    }));
    if (codeGraphNetwork) codeGraphNetwork.destroy();
    container.innerHTML = "";
    codeGraphNetwork = new vis.Network(container, {
        nodes: new vis.DataSet(visNodes), edges: new vis.DataSet(visEdges)
    }, {
        autoResize: true, interaction: { hover: true, navigationButtons: true, keyboard: true, multiselect: true },
        physics: { enabled: true, stabilization: { iterations: 180 }, barnesHut: { gravitationalConstant: -4500, springLength: 130, springConstant: 0.035 } },
        nodes: { shadow: { enabled: true, size: 8, x: 0, y: 3 } },
        edges: { arrows: { to: { enabled: true, scaleFactor: 0.55 } } }
    });
    codeGraphNetwork.on("click", params => {
        const id = params.nodes[0];
        if (!id) return;
        const n = nodes.find(item => item.id === id);
        if (!n) return;
        const details = document.getElementById("code-graph-details");
        if (details) details.innerHTML = `<strong>${escapeHtml(n.type.toUpperCase())}: ${escapeHtml(n.label)}</strong> · ${escapeHtml(n.file || "")} ${n.line ? `· Line ${n.line}` : ""}`;
        if (n.file) { const openBtn = document.createElement("button"); openBtn.className = "btn btn-outline-sm"; openBtn.textContent = "Open source file"; openBtn.onclick = () => inspectFile(n.file); if (details) details.appendChild(openBtn); }
    });
}

function searchCodeGraph() {
    if (!codeGraphNetwork || !codeGraphData) return;
    const q = (document.getElementById("code-graph-search")?.value || "").trim().toLowerCase();
    if (!q) { codeGraphNetwork.unselectAll(); return; }
    const match = codeGraphData.nodes.find(n => n.label.toLowerCase().includes(q) || (n.file || "").toLowerCase().includes(q));
    if (match) {
        codeGraphNetwork.selectNodes([match.id]);
        codeGraphNetwork.focus(match.id, { scale: 1.25, animation: { duration: 500, easingFunction: "easeInOutQuad" } });
    }
}

function resetCodeGraph() {
    document.getElementById("code-graph-search").value = "";
    if (codeGraphNetwork) { codeGraphNetwork.unselectAll(); codeGraphNetwork.fit({ animation: true }); }
}

function renderASTSymbols(filter, understandingData) {
    const data = understandingData || currentAnalysisData?.code_understanding || {};
    const container = document.getElementById("ast-symbols-list");
    container.innerHTML = "";

    const items = [];
    if (filter === "all" || filter === "classes") {
        (data.classes || []).forEach(c => items.push({ type: "Class", ...c }));
    }
    if (filter === "all" || filter === "functions") {
        (data.functions || []).forEach(fn => items.push({ type: "Function", ...fn }));
    }

    if (items.length === 0) {
        container.innerHTML = "<p class='subtitle-text'>No AST symbols matching criteria.</p>";
        return;
    }

    items.forEach(item => {
        const isClass = item.type === "Class";
        const icon = isClass ? "🏛️" : "⚡";
        const argsText = item.args ? `(${item.args.join(", ")})` : "";
        const div = document.createElement("div");
        div.className = "stacked-item";
        div.innerHTML = `
            <div class="stacked-title">
                <span>${icon} <strong>${item.name}</strong>${argsText}</span>
                <span class="badge-tag">${item.file}:L${item.line}</span>
            </div>
            <p class="stacked-desc">${item.explanation || "Executable code routine."}</p>
        `;
        container.appendChild(div);
    });
}

function filterAST(type, btn) {
    document.querySelectorAll("#tab-understanding .filter-pill").forEach(p => p.classList.remove("active"));
    btn.classList.add("active");
    renderASTSymbols(type);
}

function renderBugs(bugs) {
    const container = document.getElementById("bugs-list-container");
    container.innerHTML = "";

    if (bugs.length === 0) {
        container.innerHTML = "<div class='pane-card'><p>🎉 Zero security vulnerabilities or anti-patterns detected!</p></div>";
        return;
    }

    bugs.forEach(b => {
        const card = document.createElement("div");
        card.className = `issue-card ${b.severity}`;
        card.innerHTML = `
            <div class="issue-top">
                <span class="severity-pill ${b.severity}">${b.severity}</span>
                <span class="issue-location" onclick="inspectFile('${b.file}')" style="cursor:pointer;" title="Click to view file">
                    📄 ${b.file}:${b.line} ↗
                </span>
            </div>
            <h4 class="issue-title">${b.title}</h4>
            <p class="issue-desc">${b.description}</p>
            ${b.code_snippet ? `<pre class="code-snippet-box"><code>${escapeHtml(b.code_snippet)}</code></pre>` : ""}
            <div class="remediation-box">
                <strong>💡 Remediation:</strong> ${b.recommendation}
            </div>
        `;
        container.appendChild(card);
    });
}

function filterBugs(severity, btn) {
    document.querySelectorAll("#tab-bugs .filter-pill").forEach(p => p.classList.remove("active"));
    btn.classList.add("active");

    if (severity === "ALL") {
        renderBugs(allBugsCache);
    } else {
        const filtered = allBugsCache.filter(b => b.severity === severity);
        renderBugs(filtered);
    }
}

function renderReview(review) {
    // Complex functions
    const compContainer = document.getElementById("complex-functions-list");
    compContainer.innerHTML = "";
    (review.complex_functions || []).forEach(cf => {
        const div = document.createElement("div");
        div.className = "stacked-item";
        div.innerHTML = `
            <div class="stacked-title">
                <span><code>${cf.function}()</code></span>
                <span class="badge-tag red">Complexity: ${cf.complexity}</span>
            </div>
            <p class="stacked-desc">${cf.recommendation}</p>
        `;
        compContainer.appendChild(div);
    });

    if (!review.complex_functions?.length) {
        compContainer.innerHTML = "<p class='subtitle-text'>No functions exceeded cyclomatic complexity threshold of 10.</p>";
    }

    // Duplicates
    const dupContainer = document.getElementById("duplicate-blocks-list");
    dupContainer.innerHTML = "";
    (review.duplicate_blocks || []).forEach(dp => {
        const div = document.createElement("div");
        div.className = "stacked-item";
        div.innerHTML = `
            <div class="stacked-title">
                <span><code>${dp.file_a}:L${dp.line_a}</code> ↔ <code>${dp.file_b}:L${dp.line_b}</code></span>
                <span class="badge-tag amber">${dp.lines_count} Lines</span>
            </div>
            <p class="stacked-desc">${dp.description} ${dp.suggestion}</p>
        `;
        dupContainer.appendChild(div);
    });

    if (!review.duplicate_blocks?.length) {
        dupContainer.innerHTML = "<p class='subtitle-text'>No duplicate code sequences found across files.</p>";
    }

    // Suggestions
    const suggContainer = document.getElementById("review-suggestions-list");
    suggContainer.innerHTML = "";
    (review.review_suggestions || []).forEach(s => {
        const div = document.createElement("div");
        div.className = "issue-card LOW";
        div.innerHTML = `
            <div class="issue-top">
                <span class="severity-pill LOW">${s.category || "Review"}</span>
                <span class="issue-location"><code>${s.file}:${s.line}</code></span>
            </div>
            <h4 class="issue-title">${s.title}</h4>
            <p class="issue-desc">${s.suggestion}</p>
        `;
        suggContainer.appendChild(div);
    });
}

function renderImprovements(improvements) {
    const container = document.getElementById("improvements-list-container");
    container.innerHTML = "";

    const list = improvements.improvements || [];
    if (list.length === 0) {
        container.innerHTML = "<div class='pane-card'><p>Codebase adheres to current idiomatic standards.</p></div>";
        return;
    }

    list.forEach(item => {
        const card = document.createElement("div");
        card.className = "diff-card";
        card.innerHTML = `
            <div class="diff-header">
                <div>
                    <span class="badge-tag">${item.category}</span>
                    <span class="issue-location" style="margin-left:8px;"><code>${item.file}:L${item.line}</code></span>
                </div>
                <span class="tech-tag" style="color:#34d399;">⚡ ${item.impact || "Optimization"}</span>
            </div>
            <h3 style="margin-bottom:6px;">${item.title}</h3>
            <p class="subtitle-text">${item.explanation}</p>
            <div class="diff-grid">
                <div class="diff-box before">
                    <div class="diff-box-title">Existing Pattern</div>
                    <pre class="diff-pre"><code>${escapeHtml(item.before || "")}</code></pre>
                </div>
                <div class="diff-box after">
                    <div class="diff-box-title">Improved / Optimized</div>
                    <pre class="diff-pre"><code>${escapeHtml(item.after || "")}</code></pre>
                </div>
            </div>
            <div class="remediation-box" style="margin-top:14px;">
                <strong>🚀 Expected Gain:</strong> ${item.benefit || "Improved performance and readability"}
            </div>
        `;
        container.appendChild(card);
    });
}

// ================= FILE INSPECTOR MODAL =================

async function inspectFile(filePath) {
    if (!currentAnalysisId) return;

    try {
        const resp = await fetch(`/api/file-content?analysis_id=${encodeURIComponent(currentAnalysisId)}&path=${encodeURIComponent(filePath)}`);
        if (!resp.ok) {
            alert("Could not load file contents.");
            return;
        }

        const fileData = await resp.json();
        document.getElementById("modal-filename").innerText = fileData.name;
        document.getElementById("modal-filepath").innerText = fileData.path;

        const linesContainer = document.getElementById("modal-code-lines");
        linesContainer.innerHTML = "";

        const lines = fileData.content.split("\n");
        lines.forEach((lineText, idx) => {
            const lineNo = idx + 1;
            const row = document.createElement("div");
            row.className = "code-line-row";
            row.id = `code-line-${lineNo}`;
            row.innerHTML = `
                <span class="line-num">${lineNo}</span>
                <span class="line-code">${escapeHtml(lineText || " ")}</span>
            `;
            linesContainer.appendChild(row);
        });

        document.getElementById("code-modal").classList.remove("hidden");
    } catch (e) {
        alert("Failed retrieving file content: " + e.message);
    }
}

function closeCodeModal() {
    document.getElementById("code-modal").classList.add("hidden");
}

// Close modal on escape key
document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeCodeModal();
});

// ================= EXPORTS & TABS =================

function switchTab(tabId, btn) {
    document.querySelectorAll(".tab-pane").forEach(pane => pane.classList.remove("active"));
    document.querySelectorAll(".sidebar-menu .menu-item").forEach(item => item.classList.remove("active"));

    const targetPane = document.getElementById(tabId);
    if (targetPane) targetPane.classList.add("active");
    if (btn) btn.classList.add("active");
}

function copyReadmeText() {
    const text = document.getElementById("readme-preview-content").innerText;
    navigator.clipboard.writeText(text).then(() => {
        alert("README.md copied to clipboard!");
    });
}

function exportMarkdownDoc() {
    if (currentAnalysisId) {
        window.location.href = `/api/export-docs/${currentAnalysisId}`;
    }
}

function exportJsonReport() {
    if (currentAnalysisId) {
        window.location.href = `/api/export-json/${currentAnalysisId}`;
    }
}

function escapeHtml(str) {
    if (!str) return "";
    return str
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#039;");
}


// ================= GITVIZZ-INSPIRED REPOSITORY EXPLORATION =================
async function inspectFile(path) {
    if (!currentAnalysisId) return;
    try {
        const response = await fetch(`/api/file-content?analysis_id=${encodeURIComponent(currentAnalysisId)}&path=${encodeURIComponent(path)}`);
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || 'Unable to read file');
        const viewer = document.getElementById('repository-code-viewer');
        if (viewer) viewer.textContent = data.content;
        const title = document.getElementById('code-viewer-path');
        if (title) title.textContent = data.path;
        const status = document.getElementById('code-viewer-status');
        if (status) status.textContent = `${data.content.split('\n').length} lines`;
        const codeTab = document.getElementById('tab-code');
        if (codeTab && !codeTab.classList.contains('active')) {
            const btn = [...document.querySelectorAll('.menu-item')].find(b => b.getAttribute('onclick')?.includes("tab-code"));
            if (btn) switchTab('tab-code', btn);
        }
    } catch (error) { showError(error.message); }
}

async function searchRepositoryCode() {
    const q = document.getElementById('code-search-query')?.value.trim();
    const out = document.getElementById('code-search-results');
    if (!q || !out) return;
    out.textContent = 'Searching repository...';
    try {
        const r = await fetch(`/api/code-search?analysis_id=${encodeURIComponent(currentAnalysisId)}&q=${encodeURIComponent(q)}`);
        const data = await r.json();
        if (!r.ok) throw new Error(data.error || 'Search failed');
        out.innerHTML = '';
        if (!data.results.length) { out.textContent = 'No matching lines found.'; return; }
        data.results.forEach(item => {
            const row = document.createElement('div'); row.className = 'stacked-item';
            const button = document.createElement('button'); button.className = 'btn btn-outline-sm'; button.textContent = `${item.path}:${item.line}`; button.onclick = () => inspectFile(item.path);
            const code = document.createElement('code'); code.textContent = item.text;
            row.append(button, code); out.appendChild(row);
        });
        if (data.truncated) out.insertAdjacentText('afterbegin', 'Showing first 100 matches. ');
    } catch (e) { out.textContent = e.message; }
}

let repositoryChatHistory = [];

async function askRepository() {
    const question = document.getElementById('repo-chat-question')?.value.trim();
    const answer = document.getElementById('repo-chat-answer');
    const evidence = document.getElementById('repo-chat-evidence');
    const button = document.querySelector('#tab-chat button[onclick="askRepository()"]');
    if (!question) return;
    answer.textContent = 'Asking OpenAI with repository-grounded context...'; evidence.innerHTML = '';
    if (button) button.disabled = true;
    repositoryChatHistory.push({ role: 'user', content: question });
    try {
        const r = await fetch('/api/repository-chat', {method:'POST', headers:csrfHeaders({'Content-Type':'application/json'}), body:JSON.stringify({analysis_id:currentAnalysisId, question, history:repositoryChatHistory.slice(-12,-1)})});
        const data = await r.json();
        if (!r.ok) {
            repositoryChatHistory.pop();
            throw new Error(data.error || 'Chat request failed');
        }
        repositoryChatHistory.push({ role: 'assistant', content: data.answer });
        answer.textContent = data.answer;
        if (data.notice) {
            const notice = document.createElement('small');
            notice.className = 'chat-provider-notice';
            notice.textContent = data.notice;
            answer.appendChild(document.createElement('br'));
            answer.appendChild(notice);
        }
        (data.evidence || []).forEach(item => {
            const row = document.createElement('div'); row.className = 'stacked-item';
            const title = document.createElement('strong'); title.textContent = item.file;
            const desc = document.createElement('p'); desc.textContent = item.summary || '';
            const symbols = document.createElement('small'); symbols.textContent = `Classes: ${(item.classes||[]).join(', ') || 'none'} · Functions: ${(item.functions||[]).join(', ') || 'none'}`;
            const open = document.createElement('button'); open.className='btn btn-outline-sm'; open.textContent='Open file'; open.onclick=()=>inspectFile(item.file);
            row.append(title,desc,symbols,open); evidence.appendChild(row);
        });
        const input = document.getElementById('repo-chat-question');
        if (input) input.value = '';
    } catch(e) { answer.textContent = e.message; }
    finally { if (button) button.disabled = false; }
}

let generatedRepositoryContext = '';
async function buildRepositoryContext() {
    const question = document.getElementById('context-question')?.value || '';
    const max_chars = Number(document.getElementById('context-budget')?.value || 24000);
    const summary = document.getElementById('context-summary');
    summary.textContent = 'Building context from repository files...';
    try {
        const r = await fetch('/api/context', {method:'POST',headers:csrfHeaders({'Content-Type':'application/json'}),body:JSON.stringify({analysis_id:currentAnalysisId,question,max_chars})});
        const data = await r.json(); if (!r.ok) throw new Error(data.error || 'Context build failed');
        generatedRepositoryContext = data.context;
        document.getElementById('context-output').value = data.context;
        summary.textContent = `Included ${data.included_files.length} files · ${data.characters.toLocaleString()} characters · approximately ${data.approx_tokens.toLocaleString()} tokens. Large files may be truncated to fit the budget.`;
    } catch(e) { summary.textContent = e.message; }
}
function copyRepositoryContext() {
    const text = document.getElementById('context-output')?.value || generatedRepositoryContext;
    if (text) navigator.clipboard.writeText(text).then(()=>{document.getElementById('context-summary').textContent='Context copied to clipboard.';}).catch(()=>showError('Clipboard access failed. Select and copy the text manually.'));
}
function downloadRepositoryContext() {
    const text = document.getElementById('context-output')?.value || generatedRepositoryContext;
    if (!text) return;
    const blob = new Blob([text],{type:'text/markdown'}); const url=URL.createObjectURL(blob);
    const a=document.createElement('a'); a.href=url; a.download='repository-context.md'; a.click(); URL.revokeObjectURL(url);
}
