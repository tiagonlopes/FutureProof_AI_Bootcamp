import logging
import os
import warnings
from typing import Optional, TypedDict

import pandas as pd
from pydantic import BaseModel, Field

from langchain_core.prompts import ChatPromptTemplate
from langgraph.graph import StateGraph, END

logger = logging.getLogger(__name__)
WORKFLOW_NAME = "eda_workflow"
LOG_PATH = os.path.join(os.getcwd(), "logs/")
PROMPTS_DIR = os.path.join(os.path.dirname(__file__), "prompts")


def load_prompt(filename: str) -> str:
    """Load a prompt template from the prompts directory."""
    prompt_path = os.path.join(PROMPTS_DIR, filename)
    with open(prompt_path, "r") as f:
        return f.read()


# Column-typing rules shared by the analysis nodes, so every step treats
# a given dataset's columns the same way.
MAX_GROUPS = 50          # most distinct values a column can have to be a grouping column
PARSE_THRESHOLD = 0.9    # share of text values that must parse to count as numbers/dates
RULE_THRESHOLD = 0.8     # share of rows a pattern must hold for to be treated as a rule

# Text that usually stands in for a missing value (compared lower-case, trimmed).
# pandas already turns "", "NA", "N/A", "null", "None" and "nan" into blanks when reading a CSV.
PLACEHOLDER_TEXT = {
    "unknown", "unk", "n/a", "na", "none", "null", "nil", "nan", "missing", "error", "err",
    "undefined", "not available", "not applicable", "tbd", "tba", "?", "??", "-", "--", ".",
    "#n/a", "#value!", "#ref!", "#div/0!", "xxx", "",
}
# Numbers often used as "missing" codes; only flagged when they are a column's min or max.
SENTINEL_NUMBERS = [-1, -9, -99, -999, -9999, 999, 9999, 99999, 999999]


def to_plain(value, max_len: int = 60):
    """Make a single value readable in an LLM prompt: blanks -> None,
    numpy numbers -> Python numbers, long text shortened."""
    if pd.isna(value):
        return None
    if hasattr(value, "item"):
        value = value.item()
    if isinstance(value, str) and len(value) > max_len:
        return value[: max_len - 3] + "..."
    return value


def sig(value, digits: int = 4):
    """Round to significant digits, so tiny and huge numbers both stay readable."""
    if value is None or pd.isna(value):
        return None
    return float(f"{float(value):.{digits}g}")


def prepare_columns(df: pd.DataFrame, max_groups: int = MAX_GROUPS) -> tuple[pd.DataFrame, dict]:
    """Classify columns by role, without relying on any column names.

    Returns a copy of the dataframe (text columns that hold numbers are
    converted to numbers) and a dict of column lists:
    - numeric: measurements to summarize/correlate (ID-like columns excluded)
    - categorical: columns to group by (text, bool and 0/1-style numeric
      columns with 2..max_groups distinct values), fewest values first
    - id_like: unique-per-row columns (identifiers), ignored in analysis
    - text_numeric: text columns converted to numbers (unparseable values -> NaN)
    - date: date/time columns, ignored as numbers and as groups
    - high_cardinality: text columns with too many values to group by
    """
    df = df.copy()
    roles = {key: [] for key in
             ["numeric", "categorical", "id_like", "text_numeric", "date", "high_cardinality"]}

    for col in df.columns:
        series = df[col]
        non_null = series.dropna()
        n_unique = non_null.nunique()
        # Unique on every row, with enough rows for that to mean something
        all_unique = len(non_null) > 10 and n_unique == len(non_null)

        if pd.api.types.is_datetime64_any_dtype(series):
            roles["date"].append(col)
        elif pd.api.types.is_bool_dtype(series):
            roles["categorical"].append(col)
        elif pd.api.types.is_numeric_dtype(series):
            is_integer = bool((non_null % 1 == 0).all()) if len(non_null) else False
            if is_integer and all_unique:
                roles["id_like"].append(col)
            elif n_unique == 2:
                roles["categorical"].append(col)   # 0/1 flag or binary target
            elif n_unique >= 2:
                roles["numeric"].append(col)
        else:
            text = non_null.astype(str).str.strip()
            if len(text) == 0:
                continue
            # Check a sample so large free-text columns stay fast
            sample = text.sample(min(len(text), 1000), random_state=0)
            as_number = pd.to_numeric(sample, errors="coerce")
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")  # pandas warns when it has to guess the date format
                as_date = pd.to_datetime(sample, errors="coerce")
            if as_number.notna().mean() >= PARSE_THRESHOLD:
                df[col] = pd.to_numeric(series.astype(str).str.strip(), errors="coerce").where(series.notna())
                roles["text_numeric"].append(col)
                roles["numeric"].append(col)
            elif as_date.notna().mean() >= PARSE_THRESHOLD:
                roles["date"].append(col)
            elif all_unique:
                roles["id_like"].append(col)
            elif 2 <= n_unique <= max_groups:
                roles["categorical"].append(col)
            elif n_unique > max_groups:
                roles["high_cardinality"].append(col)

    numeric = df[roles["numeric"]]
    df[roles["numeric"]] = numeric.where(~numeric.isin([float("inf"), float("-inf")]))
    roles["categorical"].sort(key=lambda c: df[c].nunique())
    return df, roles


def group_labels(series: pd.Series, top_n: int) -> pd.Series:
    """Turn a column into string group labels, keeping the top_n most
    frequent values and lumping the rest into "Other". Works for any
    dtype, including mixed numbers/strings, and keeps missing values as
    their own "(missing)" group."""
    labels = series.astype(str).where(series.notna(), "(missing)")
    top = labels.value_counts().index[:top_n]
    return labels.where(labels.isin(top), "Other")


class EDAWorkflow:
    """
    Exploratory Data Analysis workflow that performs consistent, first-pass analysis of datasets.
    
    Uses a fixed set of predefined analysis tools to produce structured, tabular outputs.
    Operates sequentially and deterministically through baseline EDA steps.
    
    Parameters
    ----------
    model : LLM, optional
        Language model for synthesizing findings.
    log : bool, default=False
        Whether to save analysis results to a file.
    log_path : str, optional
        Directory for log files.
    checkpointer : Checkpointer, optional
        LangGraph checkpointer for saving workflow state.
    
    Attributes
    ----------
    response : dict or None
        Stores the full response after invoke_workflow() is called.
    """
    
    def __init__(
        self,
        model=None,
        log=False,
        log_path=None,
        checkpointer: Optional[object] = None
    ):
        self.model = model
        self.log = log
        self.log_path = log_path
        self.checkpointer = checkpointer
        self.response = None
        self._compiled_graph = make_eda_baseline_workflow(
            model=model,
            log=log,
            log_path=log_path,
            checkpointer=checkpointer
        )
    
    def invoke_workflow(self, filepath: str, **kwargs):
        """
        Run EDA analysis on the provided dataset.
        
        Parameters
        ----------
        filepath : str
            Path to the dataset file.
        **kwargs
            Additional arguments passed to the underlying graph invoke method.
        
        Returns
        -------
        None
            Results are stored in self.response and accessed via getter methods.
        """
        df = pd.read_csv(filepath)
        
        response = self._compiled_graph.invoke({
            "dataframe": df.to_dict(),
            "results": {},
            "observations": {},
            "current_step": "",
            "summary": "",
            "recommendations": [],
        }, **kwargs)
        
        self.response = response
        return None
    
    def get_summary(self):
        """Retrieves the analysis summary."""
        if self.response:
            return self.response.get("summary")
    
    def get_recommendations(self):
        """Retrieves the recommendations."""
        if self.response:
            return self.response.get("recommendations")
    
    def get_results(self):
        """Retrieves the full analysis results."""
        if self.response:
            return self.response.get("results")
    
    def get_observations(self):
        """Retrieves all observations from analysis steps."""
        if self.response:
            return self.response.get("observations")


def make_eda_baseline_workflow(
    model=None,
    log=False,
    log_path=None,
    checkpointer: Optional[object] = None
):
    """
    Factory function that creates a compiled LangGraph workflow for baseline EDA.
    
    Performs automated first-pass analysis with fixed analysis steps.
    
    Parameters
    ----------
    model : LLM, optional
        Language model for synthesizing findings.
    log : bool, default=False
        Whether to save analysis results to a file.
    log_path : str, optional
        Directory for log files.
    checkpointer : Checkpointer, optional
        LangGraph checkpointer for saving workflow state.
    
    Returns
    -------
    CompiledStateGraph
        Compiled LangGraph workflow ready to process EDA requests.
    """
    if log:
        if log_path is None:
            log_path = LOG_PATH
        if not os.path.exists(log_path):
            os.makedirs(log_path)
    
    class EDAState(TypedDict):
        dataframe: dict
        results: dict
        observations: dict[str, list[str]]
        current_step: str
        summary: str
        recommendations: list[str]
    
    def profile_dataset_node(state: EDAState):
        """Generate dataset profile with basic statistics."""
        logger.info("Profiling dataset")
        df = pd.DataFrame.from_dict(state.get("dataframe"))
        results = state.get("results", {})
        
        numeric_cols = df.select_dtypes(include=["number"]).columns.tolist()
        categorical_cols = df.select_dtypes(include=["object", "category"]).columns.tolist()
        
        profile = {
            "shape": {"rows": len(df), "columns": len(df.columns)},
            "columns": df.columns.tolist(),
            "dtypes": df.dtypes.astype(str).to_dict(),
            "numeric_columns": numeric_cols,
            "categorical_columns": categorical_cols,
            "numeric_summary": (
                df[numeric_cols].describe().to_dict() if numeric_cols else {}
            ),
            "categorical_summary": {
                col: df[col].value_counts().head(10).to_dict()
                for col in categorical_cols
            },
        }
        
        results["profile_dataset"] = profile
        
        return {
            "current_step": "profile_dataset",
            "results": results,
        }
    
    def analyze_missingness_node(state: EDAState):
        """Analyze missing values in the dataset."""
        logger.info("Analyzing missingness")
        df = pd.DataFrame.from_dict(state.get("dataframe"))
        results = state.get("results", {})
        
        missing_count = df.isnull().sum().to_dict()
        missing_pct = (
            (df.isnull().sum() / len(df) * 100).round(2).to_dict()
        )
        
        high_missing = {col: pct for col, pct in missing_pct.items() if pct > 20}
        
        missingness = {
            "total_rows": len(df),
            "missing_count": missing_count,
            "missing_percentage": missing_pct,
            "high_missing_columns": high_missing,
            "complete_rows": int(df.dropna().shape[0]),
            "complete_rows_pct": (
                round(df.dropna().shape[0] / len(df) * 100, 2)
                if len(df) > 0 else 0
            ),
        }
        
        results["analyze_missingness"] = missingness
        
        return {
            "current_step": "analyze_missingness",
            "results": results,
        }
    
    def analyze_duplicates_node(state: EDAState):
        """Look for duplicated records in three ways.

        - exact duplicates: rows identical in every column
        - repeated IDs: values that occur more than once in a likely ID column
        - rows matching except for IDs: identical once ID columns are ignored.
          These are only *possible* duplicates; with few distinct values per
          column, separate real records often match by coincidence.
        """
        logger.info("Analyzing duplicates")
        raw = pd.DataFrame.from_dict(state.get("dataframe"))
        df, roles = prepare_columns(raw)
        results = state.get("results", {})

        id_unique_ratio = 0.95   # share of unique values for a column to count as a likely ID
        max_examples = 5
        n_rows = len(raw)

        def pct(count):
            return round(count / n_rows * 100, 2) if n_rows else 0.0

        plain = to_plain

        # 1. Exact duplicates (on the original values, before any conversion)
        exact_count = int(raw.duplicated().sum())
        exact_examples = []
        if exact_count:
            repeated = raw[raw.duplicated(keep=False)]
            counts = repeated.value_counts(dropna=False).head(max_examples)
            for values, copies in counts.items():
                values = values if isinstance(values, tuple) else (values,)
                exact_examples.append({
                    "row": {col: plain(v) for col, v in zip(raw.columns, values)},
                    "copies": int(copies),
                })

        # 2. Likely ID columns: text or whole-number columns that are (almost) all unique.
        # Looser than prepare_columns' id_like, which requires *every* value to be unique
        # and so would miss exactly the ID columns that contain repeats.
        id_columns = []
        for col in df.columns:
            if col in roles["date"]:
                continue
            values = df[col].dropna()
            if len(values) <= 10:
                continue
            is_numeric = pd.api.types.is_numeric_dtype(values)
            if is_numeric and not (values % 1 == 0).all():
                continue   # decimals are measurements, not IDs
            if not is_numeric:
                if not (pd.api.types.is_object_dtype(values) or pd.api.types.is_string_dtype(values)):
                    continue   # e.g. bool or category columns
                if values.astype(str).str.len().median() > 40:
                    continue   # long free text (comments, descriptions), not IDs
            if values.nunique() / len(values) >= id_unique_ratio:
                id_columns.append(col)

        id_checks = []
        for col in id_columns:
            values = raw[col].dropna()
            value_counts = values.value_counts()
            repeated_ids = value_counts[value_counts > 1]
            id_checks.append({
                "column": col,
                "rows_with_repeated_id": int(values.duplicated().sum()),
                "ids_used_more_than_once": int(len(repeated_ids)),
                "missing_ids": int(raw[col].isna().sum()),
                "examples": {str(plain(k)): int(v) for k, v in repeated_ids.head(max_examples).items()},
            })

        # 3. Rows identical once ID columns are left out
        except_ids = None
        compared = [col for col in raw.columns if col not in id_columns]
        if id_columns and compared:
            match_count = int(raw.duplicated(subset=compared).sum())
            except_ids = {
                "compared_columns": compared,
                "ignored_id_columns": id_columns,
                "rows": match_count,
                "pct_of_rows": pct(match_count),
                "note": (
                    "Possible duplicates only: these rows have a different ID but the same "
                    "values everywhere else. When the other columns have few distinct values "
                    "(e.g. item, quantity, date), separate real records often match by chance."
                ),
            }

        duplicates = {
            "total_rows": n_rows,
            "exact_duplicate_rows": exact_count,
            "exact_duplicate_pct": pct(exact_count),
            "exact_duplicate_examples": exact_examples,
            "id_columns_checked": id_checks,
            "rows_matching_except_ids": except_ids,
        }
        if not id_columns:
            duplicates["note"] = (
                "No likely ID column found, so only exact duplicates were checked. Without an ID, "
                "identical rows may still be separate real records (e.g. two identical survey answers)."
            )

        results["analyze_duplicates"] = duplicates

        return {
            "current_step": "analyze_duplicates",
            "results": results,
        }

    def analyze_validity_node(state: EDAState):
        """Check for values that are present but probably wrong.

        - placeholders standing in for missing data ("unknown", "error", -999)
        - the same category written differently ("Coffee" vs "coffee ")
        - extra spaces around text
        - text in number columns (values that could not be read as numbers)
        - a few negative values in columns that are otherwise positive
        - empty and constant columns
        - formulas between number columns that hold for most rows but not all
          (e.g. total = quantity x price)
        - categories that almost always come with one value, and the exceptions
          (e.g. every "coffee" row costs 2.0 except a few)
        """
        logger.info("Analyzing validity")
        raw = pd.DataFrame.from_dict(state.get("dataframe"))
        df, roles = prepare_columns(raw)
        results = state.get("results", {})

        max_examples = 5
        max_formula_columns = 8   # number columns tried in formulas (checks grow with the cube)
        n_rows = len(raw)

        def pct(count):
            return round(count / n_rows * 100, 2) if n_rows else 0.0

        def is_text(series):
            return pd.api.types.is_object_dtype(series) or pd.api.types.is_string_dtype(series)

        # 1. Placeholder values
        placeholders = {}
        for col in raw.columns:
            values = raw[col].dropna()
            if values.empty or pd.api.types.is_bool_dtype(values):
                continue
            if pd.api.types.is_numeric_dtype(values):
                # A code like -999 is only suspicious if it sits apart from the real values
                others = values[~values.isin(SENTINEL_NUMBERS)]
                if others.empty:
                    continue
                found = values[
                    (values.isin(SENTINEL_NUMBERS) & (values < 0) & (others.min() >= 0))
                    | (values.isin(SENTINEL_NUMBERS) & (values > 0) & (values >= 2 * others.max()))
                ]
            else:
                text = values.astype(str).str.strip().str.lower()
                found = values[text.isin(PLACEHOLDER_TEXT)]
            if len(found):
                counts = found.astype(str).str.strip().value_counts().head(max_examples)
                placeholders[col] = {
                    "rows": int(len(found)),
                    "pct_of_rows": pct(len(found)),
                    "values": {k: int(v) for k, v in counts.items()},
                }

        # 2 + 3. Same category written differently, and extra spaces
        spelling_variants = {}
        extra_spaces = {}
        for col in raw.columns:
            if col in roles["id_like"] or col in roles["date"] or col in roles["text_numeric"]:
                continue
            values = raw[col].dropna()
            if values.empty or not is_text(values):
                continue
            text = values.astype(str)
            padded = int((text != text.str.strip()).sum())
            if padded:
                extra_spaces[col] = padded
            counts = text.value_counts()
            normal = counts.index.to_series().str.strip().str.lower().str.replace(r"\s+", " ", regex=True)
            variants = {
                key: {str(v): int(c) for v, c in group.items()}
                for key, group in counts.groupby(normal.values)
                if len(group) > 1
            }
            if variants:
                spelling_variants[col] = {
                    "values_with_variants": len(variants),
                    "examples": dict(list(variants.items())[:max_examples]),
                }

        # 4. Text in number columns
        text_in_numbers = {}
        for col in raw.columns:
            values = raw[col].dropna()
            if values.empty or not is_text(values) or col in roles["date"]:
                continue
            as_number = pd.to_numeric(values.astype(str).str.strip(), errors="coerce")
            share = float(as_number.notna().mean())
            bad = values[as_number.isna()]
            if share >= 0.5 and len(bad):   # mostly numbers, but not all
                text_in_numbers[col] = {
                    "pct_readable_as_numbers": round(share * 100, 2),
                    "rows_not_numbers": int(len(bad)),
                    "examples": {str(to_plain(k)): int(v) for k, v in bad.value_counts().head(max_examples).items()},
                }

        # 5. A few negatives in an otherwise positive column
        unexpected_negatives = {}
        for col in roles["numeric"]:
            values = df[col].dropna()
            negatives = int((values < 0).sum())
            if 0 < negatives <= 0.05 * len(values):
                unexpected_negatives[col] = {"rows": negatives, "lowest": sig(values.min())}

        # 6. Empty and constant columns
        empty_columns = [c for c in raw.columns if n_rows and raw[c].isna().all()]
        constant_columns = {
            c: to_plain(raw[c].dropna().iloc[0])
            for c in raw.columns
            if raw[c].nunique(dropna=True) == 1
        }

        # 7. Formulas between number columns: c = a + b or c = a x b
        formulas = []
        formula_cols = roles["numeric"][:max_formula_columns]
        for i, a in enumerate(formula_cols):
            for b in formula_cols[i + 1:]:
                for c in formula_cols:
                    if c in (a, b):
                        continue
                    sub = df[[a, b, c]].dropna()
                    if len(sub) < 10:
                        continue
                    tolerance = 0.01 + 0.001 * sub[c].abs()
                    if (sub[c].abs() <= tolerance).mean() > 0.5:
                        continue   # mostly zeros: any formula would "hold"
                    for symbol, calculated in (("+", sub[a] + sub[b]), ("x", sub[a] * sub[b])):
                        holds = (calculated - sub[c]).abs() <= tolerance
                        share = float(holds.mean())
                        if share >= RULE_THRESHOLD:
                            formulas.append({
                                "formula": f"{c} = {a} {symbol} {b}",
                                "holds_pct": round(share * 100, 2),
                                "rows_breaking": int((~holds).sum()),
                            })
        formulas.sort(key=lambda f: f["rows_breaking"], reverse=True)

        # 8. Categories that almost always come with one value
        category_rules = []
        for cat in roles["categorical"]:
            labels = group_labels(df[cat], MAX_GROUPS)
            for num in roles["numeric"]:
                mask = df[num].notna()
                values, groups_of = df[num][mask], labels[mask]
                if len(values) < 10 or values.nunique() < 2:
                    continue
                if values.value_counts(normalize=True).iloc[0] >= 0.5:
                    continue   # one value dominates anyway; the category explains nothing
                usual = values.groupby(groups_of).agg(lambda s: s.mode().iloc[0])
                matches = values == groups_of.map(usual)
                share = float(matches.mean())
                if RULE_THRESHOLD <= share < 1:
                    per_group = matches.groupby(groups_of).agg(["size", "sum"])
                    per_group["different"] = per_group["size"] - per_group["sum"]
                    per_group = per_group[per_group["different"] > 0].sort_values("different", ascending=False)
                    category_rules.append({
                        "columns": [cat, num],
                        "holds_pct": round(share * 100, 2),
                        "rows_breaking": int((~matches).sum()),
                        "groups_with_exceptions": {
                            str(g): {"usual_value": to_plain(usual[g]), "rows_different": int(row["different"])}
                            for g, row in per_group.head(max_examples).iterrows()
                        },
                    })
        category_rules.sort(key=lambda r: r["rows_breaking"], reverse=True)

        checks = {
            "placeholder_values": placeholders,
            "spelling_variants": spelling_variants,
            "extra_spaces": extra_spaces,
            "text_in_number_columns": text_in_numbers,
            "unexpected_negatives": unexpected_negatives,
            "empty_columns": empty_columns,
            "constant_columns": constant_columns,
            "formulas_with_exceptions": [f for f in formulas if f["rows_breaking"]][:10],
            "category_value_rules_with_exceptions": category_rules[:10],
        }
        validity = {
            "total_rows": n_rows,
            "checks_with_findings": [name for name, found in checks.items() if found],
            **checks,
            # Formulas that hold on every row mean a column is fully derived from others
            "derived_columns": [f["formula"] for f in formulas if not f["rows_breaking"]][:10],
        }

        results["analyze_validity"] = validity

        return {
            "current_step": "analyze_validity",
            "results": results,
        }

    def analyze_outliers_node(state: EDAState):
        """Describe the shape of each number column and flag outliers.

        - skew: whether values pile up on one side (may need a log transform)
        - outliers by the IQR rule: below Q1 - 1.5*IQR or above Q3 + 1.5*IQR,
          plus "extreme" ones beyond 3*IQR
        - zeros, negatives, and spikes (one value taking half the rows or more)
        """
        logger.info("Analyzing outliers")
        df, roles = prepare_columns(pd.DataFrame.from_dict(state.get("dataframe")))
        results = state.get("results", {})

        max_columns = 15   # columns reported, most outliers first

        def shape(skew):
            size = abs(skew)
            side = "right" if skew > 0 else "left"
            if size < 0.5:
                return "roughly symmetric"
            if size < 1:
                return f"moderately {side}-skewed"
            return f"highly {side}-skewed"

        columns = []
        for col in roles["numeric"]:
            values = df[col].dropna()
            if len(values) < 5:
                continue
            q1, q3 = values.quantile(0.25), values.quantile(0.75)
            iqr = q3 - q1
            skew = float(values.skew()) if values.nunique() > 2 else 0.0
            info = {
                "column": col,
                "values": int(len(values)),
                "distinct_values": int(values.nunique()),
                "min": sig(values.min()),
                "median": sig(values.median()),
                "max": sig(values.max()),
                "skew": round(skew, 2),
                "shape": shape(skew),
                "zeros_pct": round(float((values == 0).mean()) * 100, 2),
                "negatives_pct": round(float((values < 0).mean()) * 100, 2),
            }
            top_share = values.value_counts(normalize=True)
            if top_share.iloc[0] >= 0.5 and values.nunique() > 2:
                info["spike"] = {"value": sig(top_share.index[0]), "pct_of_values": round(float(top_share.iloc[0]) * 100, 2)}
            if iqr > 0:
                low, high = q1 - 1.5 * iqr, q3 + 1.5 * iqr
                below, above = values[values < low], values[values > high]
                extreme = int(((values < q1 - 3 * iqr) | (values > q3 + 3 * iqr)).sum())
                info["outliers"] = {
                    "normal_range": [sig(low), sig(high)],
                    "below": int(len(below)),
                    "above": int(len(above)),
                    "pct_of_values": round((len(below) + len(above)) / len(values) * 100, 2),
                    "extreme": extreme,
                    "lowest": [sig(v) for v in below.nsmallest(3)],
                    "highest": [sig(v) for v in above.nlargest(3)],
                }
            else:
                info["outliers"] = None
                info["note"] = "At least half the values are the same, so the IQR rule does not apply."
            columns.append(info)

        columns.sort(
            key=lambda c: ((c["outliers"] or {}).get("pct_of_values", 0), abs(c["skew"])),
            reverse=True,
        )
        outliers = {
            "columns_checked": len(columns),
            "columns_with_outliers": [c["column"] for c in columns if c["outliers"] and c["outliers"]["pct_of_values"] > 0],
            "highly_skewed_columns": [c["column"] for c in columns if abs(c["skew"]) >= 1],
            "columns": columns[:max_columns],
        }
        if len(columns) > max_columns:
            outliers["columns_not_shown"] = [c["column"] for c in columns[max_columns:]]
        if not columns:
            outliers["note"] = "No number columns with enough values to check."

        results["analyze_outliers"] = outliers

        return {
            "current_step": "analyze_outliers",
            "results": results,
        }

    def analyze_dates_node(state: EDAState):
        """Check date columns: range, values that are not dates, future or very
        old dates, rows per month (or year) and weekday, gaps, and spike days."""
        logger.info("Analyzing dates")
        raw = pd.DataFrame.from_dict(state.get("dataframe"))
        _, roles = prepare_columns(raw)
        results = state.get("results", {})

        max_examples = 5
        now = pd.Timestamp.now()
        weekdays = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

        date_columns = {}
        for col in roles["date"]:
            original = raw[col]
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")   # pandas warns when it has to guess the format
                if pd.api.types.is_datetime64_any_dtype(original):
                    dates = original
                else:
                    text = original.astype(str).str.strip().where(original.notna())
                    dates = pd.to_datetime(text, errors="coerce", utc=True)
            if getattr(dates.dt, "tz", None) is not None:
                dates = dates.dt.tz_convert(None)

            not_dates = original[original.notna() & dates.isna()]
            valid = dates.dropna()
            info = {
                "rows_with_date": int(len(valid)),
                "missing": int(original.isna().sum()),
                "not_a_date": int(len(not_dates)),
                "not_a_date_examples": {
                    str(to_plain(k)): int(v) for k, v in not_dates.value_counts().head(max_examples).items()
                },
            }
            if valid.empty:
                date_columns[col] = info
                continue

            day = valid.dt.normalize()
            has_time = bool((valid != day).any())
            show = (lambda t: str(t)) if has_time else (lambda t: str(t.date()))
            info.update({
                "first": show(valid.min()),
                "last": show(valid.max()),
                "span_days": int((valid.max() - valid.min()).days),
                "has_time_of_day": has_time,
                "future_dates": int((valid > now).sum()),
                "before_1900": int((valid < pd.Timestamp("1900-01-01")).sum()),
            })

            # The counts below leave out future and pre-1900 dates, so one typo
            # (e.g. 2099) does not stretch the range and hide the real pattern
            plausible = valid[(valid <= now) & (valid >= pd.Timestamp("1900-01-01"))]
            if len(plausible) < len(valid):
                info["note"] = "Counts and gaps below leave out future and pre-1900 dates."
            if plausible.empty:
                date_columns[col] = info
                continue
            valid, day = plausible, plausible.dt.normalize()
            span = int((valid.max() - valid.min()).days)

            # Rows per month, or per year for long ranges; empty periods shown as 0
            freq = "M" if span <= 3 * 366 else "Y"
            periods = valid.dt.to_period(freq)
            per_period = periods.value_counts().reindex(
                pd.period_range(periods.min(), periods.max(), freq=freq), fill_value=0
            )
            info["rows_per_" + ("month" if freq == "M" else "year")] = {
                str(p): int(n) for p, n in per_period.tail(40).items()   # most recent 40
            }
            info["empty_periods"] = int((per_period == 0).sum())

            per_weekday = valid.dt.day_name().value_counts().reindex(weekdays, fill_value=0)
            info["rows_per_weekday"] = {d: int(n) for d, n in per_weekday.items()}
            median_weekday = per_weekday.median()
            if median_weekday:
                info["busiest_weekday_vs_median"] = round(float(per_weekday.max() / median_weekday), 2)

            # Gaps between consecutive days that have rows, and days far busier than usual
            per_day = day.value_counts().sort_index()
            if len(per_day) > 1:
                gaps = per_day.index.to_series().diff().dt.days
                largest = gaps.idxmax()
                info["largest_gap_days"] = int(gaps.max())
                info["largest_gap_ends"] = str(largest.date())
                info["days_without_rows"] = int(span + 1 - len(per_day))
            median_day = float(per_day.median())
            spikes = per_day[per_day > 3 * median_day].sort_values(ascending=False)
            info["median_rows_per_day"] = median_day
            info["spike_days"] = {str(d.date()): int(n) for d, n in spikes.head(max_examples).items()}

            date_columns[col] = info

        dates_result = {"date_columns": date_columns}
        if not date_columns:
            dates_result["note"] = "No date columns found."

        results["analyze_dates"] = dates_result

        return {
            "current_step": "analyze_dates",
            "results": results,
        }

    def compute_aggregates_node(state: EDAState):
        """Compute group-by aggregates on key columns.
        
        Grouping columns are chosen by prepare_columns (text, bool and 0/1
        columns with a manageable number of values; IDs and dates excluded).
        For each one, the largest groups are summarized against the numeric
        columns; smaller groups are combined into "Other".
        """
        logger.info("Computing aggregates")
        df, roles = prepare_columns(pd.DataFrame.from_dict(state.get("dataframe")))
        results = state.get("results", {})
        
        max_key_columns = 3      # grouping columns to report
        max_numeric_columns = 8  # numeric columns summarized per group
        top_n_groups = 12        # groups shown per key; the rest become "Other"
        
        key_cols = roles["categorical"][:max_key_columns]
        numeric_cols = roles["numeric"][:max_numeric_columns]
        
        def clean(value):
            return None if pd.isna(value) else round(float(value), 2)
        
        group_aggregates = {}
        for key in key_cols:
            labels = group_labels(df[key], top_n_groups)
            grouped = df[numeric_cols].groupby(labels, sort=False)
            sizes = labels.value_counts()
            means = grouped.mean() if numeric_cols else None
            medians = grouped.median() if numeric_cols else None
            
            groups = {}
            for label, rows in sizes.items():
                summary = {"rows": int(rows), "pct_of_rows": round(rows / len(df) * 100, 2)}
                if numeric_cols:
                    summary["mean"] = {c: clean(means.loc[label, c]) for c in numeric_cols}
                    summary["median"] = {c: clean(medians.loc[label, c]) for c in numeric_cols}
                groups[label] = summary
            
            group_aggregates[key] = {
                "distinct_values": int(df[key].nunique(dropna=False)),
                "groups": groups,
            }
        
        aggregates = {
            "key_columns": key_cols,
            "numeric_columns": numeric_cols,
            "overall": {
                "rows": len(df),
                "mean": {c: clean(df[c].mean()) for c in numeric_cols},
                "median": {c: clean(df[c].median()) for c in numeric_cols},
            },
            "group_aggregates": group_aggregates,
            "column_roles": roles,
        }
        if len(roles["categorical"]) > max_key_columns:
            aggregates["key_columns_not_shown"] = roles["categorical"][max_key_columns:]
        if len(roles["numeric"]) > max_numeric_columns:
            aggregates["numeric_columns_not_shown"] = roles["numeric"][max_numeric_columns:]
        if not key_cols:
            aggregates["note"] = (
                f"No columns suitable for grouping (need 2-{MAX_GROUPS} distinct values, "
                "excluding IDs and dates)."
            )
        
        results["compute_aggregates"] = aggregates
        
        return {
            "current_step": "compute_aggregates",
            "results": results,
        }
    
    def analyze_relationships_node(state: EDAState):
        """Analyze relationships between variables.
        
        Covers three kinds of pairs, using the column roles from prepare_columns:
        - numeric vs numeric: Pearson (linear) and Spearman (monotonic) correlation
        - categorical vs numeric: eta squared (share of variance explained by groups)
        - categorical vs categorical: Cramer's V (strength of association)
        """
        logger.info("Analyzing relationships")
        df, roles = prepare_columns(pd.DataFrame.from_dict(state.get("dataframe")))
        results = state.get("results", {})
        
        max_pairs = 15    # pairs reported per type, strongest first
        
        def strength(value):
            value = abs(value)
            if value >= 0.7:
                return "strong"
            if value >= 0.4:
                return "moderate"
            if value >= 0.2:
                return "weak"
            return "negligible"
        
        numeric_cols = roles["numeric"]
        categorical_cols = roles["categorical"]
        # String labels work for any dtype (bool, 0/1, mixed) and keep missing as a group
        labels = {col: group_labels(df[col], MAX_GROUPS) for col in categorical_cols}
        
        # 1. Numeric vs numeric
        numeric_pairs = []
        if len(numeric_cols) >= 2:
            pearson = df[numeric_cols].corr(method="pearson")
            spearman = df[numeric_cols].corr(method="spearman")
            for i, col_a in enumerate(numeric_cols):
                for col_b in numeric_cols[i + 1:]:
                    r = pearson.loc[col_a, col_b]
                    if pd.isna(r):
                        continue  # e.g. a constant column or too few rows
                    numeric_pairs.append({
                        "columns": [col_a, col_b],
                        "pearson": round(float(r), 3),
                        "spearman": round(float(spearman.loc[col_a, col_b]), 3),
                        "strength": strength(r),
                    })
            numeric_pairs.sort(key=lambda p: abs(p["pearson"]), reverse=True)
        
        # 2. Categorical vs numeric (eta squared = between-group SS / total SS)
        categorical_numeric = []
        for cat in categorical_cols:
            for num in numeric_cols:
                values = df[num]
                mask = values.notna()
                values, groups_of = values[mask], labels[cat][mask]
                if len(values) < 3:
                    continue
                total_ss = ((values - values.mean()) ** 2).sum()
                if total_ss == 0:
                    continue
                groups = values.groupby(groups_of)
                between_ss = (groups.count() * (groups.mean() - values.mean()) ** 2).sum()
                eta_sq = float(between_ss / total_ss)
                categorical_numeric.append({
                    "columns": [cat, num],
                    "eta_squared": round(eta_sq, 3),
                    # sqrt(eta^2) is on the same 0-1 scale as |r|
                    "strength": strength(eta_sq ** 0.5),
                })
        categorical_numeric.sort(key=lambda p: p["eta_squared"], reverse=True)
        
        # 3. Categorical vs categorical (Cramer's V from chi-squared)
        categorical_pairs = []
        for i, col_a in enumerate(categorical_cols):
            for col_b in categorical_cols[i + 1:]:
                table = pd.crosstab(labels[col_a], labels[col_b])
                n = table.values.sum()
                k = min(table.shape) - 1
                if n == 0 or k == 0:
                    continue
                expected = (
                    table.sum(axis=1).values[:, None] * table.sum(axis=0).values[None, :] / n
                )
                chi2 = (((table.values - expected) ** 2) / expected).sum()
                cramers_v = float((chi2 / (n * k)) ** 0.5)
                categorical_pairs.append({
                    "columns": [col_a, col_b],
                    "cramers_v": round(cramers_v, 3),
                    "strength": strength(cramers_v),
                })
        categorical_pairs.sort(key=lambda p: p["cramers_v"], reverse=True)
        
        all_pairs = numeric_pairs + categorical_numeric + categorical_pairs
        relationships = {
            "numeric_columns": numeric_cols,
            "categorical_columns": categorical_cols,
            "excluded_columns": {
                "id_like": roles["id_like"],
                "date": roles["date"],
                "high_cardinality": roles["high_cardinality"],
            },
            "pairs_tested": len(all_pairs),
            "numeric_correlations": numeric_pairs[:max_pairs],
            "categorical_numeric_associations": categorical_numeric[:max_pairs],
            "categorical_associations": categorical_pairs[:max_pairs],
            "strong_relationships": [p["columns"] for p in all_pairs if p["strength"] == "strong"][:max_pairs],
        }
        
        results["analyze_relationships"] = relationships
        
        return {
            "current_step": "analyze_relationships",
            "results": results,
        }
    
    def extract_observations_node(state: EDAState):
        """Extract observations from the latest analysis results using LLM."""
        logger.info("Extracting observations")
        
        current_step = state.get("current_step", "")
        results = state.get("results", {})
        observations = state.get("observations", {})
        
        if model is None or not current_step or current_step not in results:
            return {"observations": observations}
        
        step_results = results.get(current_step, {})
        
        class ObservationOutput(BaseModel):
            observations: list[str] = Field(description="1-2 concise, actionable observations")
        
        observation_prompt = ChatPromptTemplate.from_messages([
            ("system", load_prompt("extract_observations_system.txt")),
            ("human", load_prompt("extract_observations_human.txt")),
        ])
        
        chain = observation_prompt | model.with_structured_output(ObservationOutput)
        response = chain.invoke({
            "step_name": current_step.replace("_", " ").title(),
            "results": str(step_results)
        })
        
        observations[current_step] = response.observations
        
        return {
            "observations": observations,
        }
    
    def synthesize_findings_node(state: EDAState):
        """Synthesize accumulated findings into summary and recommendations."""
        logger.info("Synthesizing findings")
        
        observations = state.get("observations", {})
        
        if model is None:
            return {
                "summary": "No LLM provided for synthesis",
                "recommendations": [],
            }
        
        class SynthesisOutput(BaseModel):
            summary: str = Field(description="A concise 2-3 sentence summary of key findings")
            recommendations: list[str] = Field(description="3-5 actionable recommendations")
        
        all_observations = []
        for step_name, step_obs in observations.items():
            all_observations.append(f"\n{step_name.replace('_', ' ').title()}:")
            for obs in step_obs:
                all_observations.append(f"  - {obs}")
        
        observations_text = "\n".join(all_observations)
        
        synthesis_prompt = ChatPromptTemplate.from_messages([
            ("system", load_prompt("synthesize_findings_system.txt")),
            ("human", load_prompt("synthesize_findings_human.txt")),
        ])
        
        chain = synthesis_prompt | model.with_structured_output(SynthesisOutput)
        response = chain.invoke({"observations": observations_text})
        
        return {
            "summary": response.summary,
            "recommendations": response.recommendations,
        }
    
    workflow = StateGraph(EDAState)
    
    workflow.add_node("profile_dataset", profile_dataset_node)
    workflow.add_node("extract_observations_1", extract_observations_node)
    workflow.add_node("analyze_missingness", analyze_missingness_node)
    workflow.add_node("extract_observations_2", extract_observations_node)
    workflow.add_node("analyze_duplicates", analyze_duplicates_node)
    workflow.add_node("extract_observations_3", extract_observations_node)
    workflow.add_node("analyze_validity", analyze_validity_node)
    workflow.add_node("extract_observations_4", extract_observations_node)
    workflow.add_node("analyze_outliers", analyze_outliers_node)
    workflow.add_node("extract_observations_5", extract_observations_node)
    workflow.add_node("analyze_dates", analyze_dates_node)
    workflow.add_node("extract_observations_6", extract_observations_node)
    workflow.add_node("compute_aggregates", compute_aggregates_node)
    workflow.add_node("extract_observations_7", extract_observations_node)
    workflow.add_node("analyze_relationships", analyze_relationships_node)
    workflow.add_node("extract_observations_8", extract_observations_node)
    workflow.add_node("synthesize_findings", synthesize_findings_node)
    
    workflow.set_entry_point("profile_dataset")
    
    workflow.add_edge("profile_dataset", "extract_observations_1")
    workflow.add_edge("extract_observations_1", "analyze_missingness")
    workflow.add_edge("analyze_missingness", "extract_observations_2")
    workflow.add_edge("extract_observations_2", "analyze_duplicates")
    workflow.add_edge("analyze_duplicates", "extract_observations_3")
    workflow.add_edge("extract_observations_3", "analyze_validity")
    workflow.add_edge("analyze_validity", "extract_observations_4")
    workflow.add_edge("extract_observations_4", "analyze_outliers")
    workflow.add_edge("analyze_outliers", "extract_observations_5")
    workflow.add_edge("extract_observations_5", "analyze_dates")
    workflow.add_edge("analyze_dates", "extract_observations_6")
    workflow.add_edge("extract_observations_6", "compute_aggregates")
    workflow.add_edge("compute_aggregates", "extract_observations_7")
    workflow.add_edge("extract_observations_7", "analyze_relationships")
    workflow.add_edge("analyze_relationships", "extract_observations_8")
    workflow.add_edge("extract_observations_8", "synthesize_findings")
    workflow.add_edge("synthesize_findings", END)
    
    app = workflow.compile(checkpointer=checkpointer, name=WORKFLOW_NAME)
    
    return app
