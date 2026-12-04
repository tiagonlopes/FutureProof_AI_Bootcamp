# EDA Workflow

An AI-powered exploratory data analysis workflow that performs consistent, first-pass analysis of datasets using LangChain and LangGraph. The workflow runs a fixed set of analysis tools, uses an LLM to extract observations after each step, and synthesizes findings into a summary with actionable recommendations.

## How It Works

The workflow follows a sequential process:
1. **Analyze**: Runs a fixed set of predefined analysis tools on the dataset
2. **Observe**: After each tool, the LLM extracts concise observations from the results
3. **Synthesize**: Once all tools have run, the LLM summarizes findings and provides actionable recommendations

This approach combines deterministic pandas-based analysis with LLM-powered interpretation.

### Analysis Steps

The graph runs eight analysis steps in a fixed order. Each one is followed by an `extract_observations` node, and the run ends with `synthesize_findings`:

```
profile_dataset → analyze_missingness → analyze_duplicates → analyze_validity →
analyze_outliers → analyze_dates → compute_aggregates → analyze_relationships →
synthesize_findings
```

| Step | What it checks |
|------|----------------|
| `profile_dataset` | Shape, column names, dtypes, a numeric summary (`describe()`), and the top 10 values of each text column |
| `analyze_missingness` | Missing count and % per column, columns over 20% missing, and complete rows |
| `analyze_duplicates` | Exact duplicate rows; repeated values in likely ID columns (≥95% unique); rows that match on everything except their ID. That last check flags *possible* duplicates only, because columns with few distinct values often match by coincidence |
| `analyze_validity` | Placeholder values (`unknown`, `error`, `-999`, …), the same category spelled differently, extra spaces, text in number columns, a few negatives in otherwise positive columns, empty and constant columns, formulas that hold for most rows but not all (e.g. `total = quantity × price`), and categories that almost always go with one value, along with their exceptions |
| `analyze_outliers` | Per number column: min/median/max, skew and shape, % zeros and negatives, spikes (one value in ≥50% of rows), and outliers by the IQR rule (1.5×IQR, with "extreme" beyond 3×IQR) |
| `analyze_dates` | Per date column: range, values that aren't dates, future and pre-1900 dates, rows per month (or per year for spans over 3 years), rows per weekday, the largest gap, and spike days (more than 3× the median day) |
| `compute_aggregates` | Mean and median of up to 8 number columns, overall and for the top 12 groups of up to 3 grouping columns (smaller groups go into "Other") |
| `analyze_relationships` | Number vs number: Pearson and Spearman. Category vs number: eta squared. Category vs category: Cramér's V. Each is labelled strong (≥0.7), moderate (≥0.4), weak (≥0.2) or negligible |

### Why These Steps

The steps are fixed rather than chosen by the LLM, so every dataset gets the same checks and two runs can be compared. They run in the order an analyst would work by hand: first check whether the data can be trusted, then describe what it says.

- **`profile_dataset`** comes first because every later result is read against the dataset's size, types and typical values.
- **`analyze_missingness`** comes next because every later statistic is computed only on the values that are present. A column that is mostly blank can't support conclusions.
- **`analyze_duplicates`**: repeated records inflate counts and averages without looking wrong, so they need to be found before anything is aggregated.
- **`analyze_validity`** catches values that are present but wrong (`unknown`, `-999`, `Coffee` vs `coffee `). The missingness step counts these as filled in, so without this step they would pass as real categories and numbers.
- **`analyze_outliers`**: a few extreme values or a skewed shape can pull a mean a long way. This step shows whether to trust the mean or the median later on.
- **`analyze_dates`**: gaps, spike days and uneven coverage over time distort any trend or per-period comparison. A row count alone doesn't reveal them.
- **`compute_aggregates`** answers the first question most people ask ("how does X differ by group?"). It reports mean and median side by side, so any skew stays visible.
- **`analyze_relationships`** comes last because correlations are easy to over-read until quality issues are known. Each pair of column types gets its own measure, so every pair is graded on the same 0–1 strength scale. Spearman sits next to Pearson to catch relationships that are consistent but not straight-line, and to resist outliers.

### Column Roles

Every step except `profile_dataset` and `analyze_missingness` classifies columns with `prepare_columns()`. It uses only the column values, never the names:

- **numeric**: measurements to summarize and correlate. Text columns where ≥90% of values parse as numbers are converted and included.
- **categorical**: columns to group by, with 2–50 distinct values. Includes booleans and 0/1 columns.
- **id_like**: unique on every row; left out of the analysis.
- **date**: text columns where ≥90% of values parse as dates.
- **high_cardinality**: text columns with too many values to group by.

The thresholds are constants at the top of `eda_workflow/eda_workflow.py`, along with the list of placeholder text and sentinel numbers that the validity step looks for:
- `MAX_GROUPS` (50)
- `PARSE_THRESHOLD` (0.9)
- `RULE_THRESHOLD` (0.8): the share of rows a formula or category rule must hold for

## Setup

### Prerequisites

- **Python 3.10 or 3.11**
- **Poetry** (dependency manager)
- **OpenAI API Key**

### Installation Steps

1. **Install Poetry** (if not already installed):
   
   **Windows (PowerShell)**:
   ```powershell
   (Invoke-WebRequest -Uri https://install.python-poetry.org -UseBasicParsing).Content | py -
   ```
   
   **macOS/Linux**:
   ```bash
   curl -sSL https://install.python-poetry.org | python3 -
   ```
   
   After installation, restart your terminal. If `poetry` command is not found:
   - **Windows**: Add `%APPDATA%\Python\Scripts` to your system PATH
   - **macOS/Linux**: Add `export PATH="$HOME/.local/bin:$PATH"` to your `~/.bashrc` or `~/.zshrc`

2. **Install dependencies**:
   ```bash
   poetry install
   ```
   
   This will install all dependencies with the exact versions specified in `poetry.lock`, ensuring consistency across all environments.

3. **Set up your OpenAI API key**:
   
   **Windows**:
   ```powershell
   copy .env.example .env
   ```
   
   **macOS/Linux**:
   ```bash
   cp .env.example .env
   ```
   
   Then edit `.env` and add your OpenAI API key:
   ```
   OPENAI_API_KEY=sk-your-key-here
   ```

### Multiple Python Versions?

If you have multiple Python versions installed and want to use a specific one:

```bash
# Tell Poetry which Python to use
poetry env use python3.11  # or python3.10

# Then install dependencies
poetry install
```

Poetry will create a virtual environment with your chosen Python version.

## Usage

### Python API

```python
from dotenv import load_dotenv
from langchain_openai import ChatOpenAI
from eda_workflow.eda_workflow import EDAWorkflow

load_dotenv()

# Initialize the workflow with an LLM
llm = ChatOpenAI(model="gpt-4o-mini", temperature=0)
workflow = EDAWorkflow(model=llm)

# Run analysis on a dataset
workflow.invoke_workflow("data/cafe_sales.csv")

# Retrieve results
summary = workflow.get_summary()              # str
recommendations = workflow.get_recommendations()  # list[str]
observations = workflow.get_observations()    # dict[str, list[str]]
results = workflow.get_results()              # dict, keyed by step name
```

`results` and `observations` are keyed by step name (for example `results["analyze_validity"]`). If no model is passed, the analysis steps still run, but `observations` stays empty and the summary reads "No LLM provided for synthesis".

### Running the Example

```bash
poetry run python example_usage.py
```

This script:
1. Saves a diagram of the LangGraph workflow to `graph.png`, overwriting the existing file.
2. Runs the full analysis on `data/cafe_sales.csv`.
3. Prints each step's results followed by its observations.
4. Prints the final summary and recommendations.

### Using Your Own Dataset

`invoke_workflow()` reads files with `pd.read_csv`, so the input must be a CSV. To analyze a different file, change `data_path` in `example_usage.py` or pass the path to `invoke_workflow()`. The `.gitignore` excludes everything in `data/` except `cafe_sales.csv`, so datasets you add there won't be committed.

### Prompts

The LLM prompts live in `eda_workflow/prompts/`:
- `extract_observations_*.txt`: asks for 1–2 specific observations per step. Each must name the column, cite the metric, and use only values from that step's results. A Calibration section holds each claim to the grade the results give it. "Moderately skewed" doesn't call for a transform, "possible duplicates" aren't confirmed, a "moderate" relationship stays moderate, and patterns aren't turned into business advice.
- `synthesize_findings_*.txt`: turns all observations into a 2–3 sentence summary and 3–5 recommendations. A possible issue becomes a recommendation to check it, not to fix it. When two steps disagree, the step that checked the point directly wins.

Edit these files to change the LLM's tone or focus without touching the code.

## Known Limitations

- **`log` / `log_path` do nothing yet.** Setting `log=True` creates the log directory (by default `logs/`), but no results are written to it.
- **`profile_dataset` uses raw pandas dtypes.** Date columns stored as text show up there as categorical. The later steps use `prepare_columns()`, which identifies them correctly.
- **Each observation sees only its own step's results.** For example, the relationships step doesn't know that the validity step found `Total Spent = Quantity × Price Per Unit`. It can therefore report the correlation between those columns as a finding, even though the formula already explains it.

## Project Structure

```
eda-workflow-start/
├── data/
│   └── cafe_sales.csv             # Sample dataset (the only data file tracked in git)
├── eda_workflow/
│   ├── __init__.py
│   ├── eda_workflow.py            # Main workflow class, analysis steps and graph
│   └── prompts/                   # LLM prompt templates
│       ├── extract_observations_system.txt
│       ├── extract_observations_human.txt
│       ├── synthesize_findings_system.txt
│       └── synthesize_findings_human.txt
├── .env.example                   # Environment variable template
├── example_usage.py               # Example script
├── graph.png                      # Workflow diagram, generated by example_usage.py (git-ignored)
├── EDA_Workflow_Map.pdf           # "EDA Workflow Map" reference document, 5 pages (git-ignored)
├── pyproject.toml                 # Dependencies configuration
├── poetry.lock                    # Locked dependency versions
└── README.md
```

**Important**: The `poetry.lock` file is committed to ensure all users get identical, tested dependency versions. `graph.png` and `EDA_Workflow_Map.pdf` are listed in `.gitignore`, so they stay local.