"""Start-up: Setup, then the Slack app in Socket Mode (`slack_app/`).

Setup runs once at start-up: it loads `.env`, configures PandasAI v3 with
LiteLLM and OpenAI, loads the semantic layer from `datasets/` and builds the
LangGraph graph that every question runs through. It is not a step a question
goes through, so it lives here and not in `engine/` or `orchestration/`.
"""

from __future__ import annotations

import logging
import os
import re
from datetime import date
from pathlib import Path
from typing import Any

import matplotlib
import pandasai as pai
import yaml
from dotenv import load_dotenv
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph.state import CompiledStateGraph
from pandasai.data_loader.loader import DatasetLoader
from pandasai.data_loader.semantic_layer_schema import SemanticLayerSchema
from pandasai.dataframe.base import DataFrame
from pandasai_litellm.litellm import LiteLLM

from slack_talk_to_data.interpreter import Classifier, build_semantic_summary
from slack_talk_to_data.orchestration import build_graph
from slack_talk_to_data.output_validation import OutputGuard
from slack_talk_to_data.slack_app import create_app, start

LLM_MODEL = "gpt-4.1-mini"

# Relative to the project root: run the agent from there.
DATASETS_DIR = Path("datasets")
DATASET_PATHS = (
    "public/users",
    "public/sessions",
    "public/subscriptions",
    "public/trials",
    "public/payments",
)

REQUIRED_ENV_VARS = (
    "OPENAI_API_KEY",
    "DB_HOST",
    "DB_PORT",
    "DB_NAME",
    "DB_USER",
    "DB_PASS",
)

# Needed only to connect to Slack, so setup() alone works without them.
# SLACK_SIGNING_SECRET is not used in Socket Mode.
SLACK_ENV_VARS = ("SLACK_BOT_TOKEN", "SLACK_APP_TOKEN")

# Values the output GuardRails block if they ever appear in an answer. They
# stay inside the guard object, never in the graph state or logs.
SECRET_ENV_VARS = (
    "DB_HOST",
    "DB_USER",
    "DB_PASS",
    "OPENAI_API_KEY",
    "SLACK_BOT_TOKEN",
    "SLACK_APP_TOKEN",
    "SLACK_SIGNING_SECRET",
)

# Who to ask for complete datasets, named in "full data" and export replies.
# Set DATA_CONTACT_SLACK_ID (a Slack member ID, not a secret) to @mention them.
DATA_CONTACT_NAME = "Tiago Lopes"
_SLACK_MEMBER_ID = re.compile(r"[UW][A-Z0-9]{2,}")

# The date the agent treats as today, e.g. 2026-09-26 for a data snapshot.
# Optional and not a secret. Unset: the database's own date stands.
ANALYSIS_DATE_VAR = "ANALYSIS_DATE"

_PLACEHOLDER = re.compile(r"\$\{([A-Z0-9_]+)\}")


class SetupError(RuntimeError):
    """Start-up cannot continue: a setting is missing or invalid."""


def check_env(required: tuple[str, ...] = REQUIRED_ENV_VARS) -> None:
    """Fail fast, naming every required variable that is missing or empty."""
    missing = [name for name in required if not os.environ.get(name)]
    if missing:
        raise SetupError(
            "Missing environment variables: "
            + ", ".join(missing)
            + ". Set them in .env (see .env.example)."
        )


def fill_placeholders(value: Any) -> Any:
    """Return a copy of `value` with every ${VAR} replaced from the environment.

    PandasAI 3.0.0 reads schema.yaml with a plain yaml.safe_load and does not
    expand variables, so Setup does it in memory. Real values are never written
    to disk.
    """
    if isinstance(value, dict):
        return {key: fill_placeholders(item) for key, item in value.items()}
    if isinstance(value, list):
        return [fill_placeholders(item) for item in value]
    if isinstance(value, str):
        return _PLACEHOLDER.sub(_env_value, value)
    return value


def _env_value(match: re.Match[str]) -> str:
    name = match.group(1)
    if name not in os.environ:
        raise SetupError(f"schema.yaml uses ${{{name}}} but {name} is not set.")
    return os.environ[name]


def load_dataset(dataset_path: str, datasets_dir: Path = DATASETS_DIR) -> DataFrame:
    """Load one semantic-layer dataset, e.g. "public/payments".

    For a Postgres source this pulls no rows: PandasAI returns a lazy
    VirtualDataFrame, and queries run in the database only when a question is
    asked.
    """
    schema_file = datasets_dir / dataset_path / "schema.yaml"
    raw = yaml.safe_load(schema_file.read_text(encoding="utf-8"))
    schema = SemanticLayerSchema(**fill_placeholders(raw))
    return DatasetLoader.create_loader_from_schema(schema, dataset_path).load()


def load_datasets() -> list[DataFrame]:
    """All semantic-layer datasets the Engine reasons over."""
    return [load_dataset(path) for path in DATASET_PATHS]


def data_contact() -> str:
    """The contact as Slack text: an @mention when DATA_CONTACT_SLACK_ID is a
    valid member ID, otherwise the plain name."""
    member_id = os.environ.get("DATA_CONTACT_SLACK_ID", "").strip()
    if _SLACK_MEMBER_ID.fullmatch(member_id):
        return f"<@{member_id}>"
    return DATA_CONTACT_NAME


def analysis_date() -> str | None:
    """ANALYSIS_DATE as YYYY-MM-DD, or None when it is unset or empty."""
    value = os.environ.get(ANALYSIS_DATE_VAR, "").strip()
    if not value:
        return None
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        raise SetupError(
            f"{ANALYSIS_DATE_VAR} must be a date like 2026-09-26, or empty."
        ) from None


def output_guard() -> OutputGuard:
    """The output GuardRails, loaded with the secret values to block."""
    return OutputGuard(os.environ.get(name, "") for name in SECRET_ENV_VARS)


def setup() -> CompiledStateGraph:
    """Run once at start-up. Returns the compiled question graph."""
    load_dotenv()
    check_env()
    today = analysis_date()
    # Draw charts straight to image files. The default macOS backend opens a
    # window, and macOS kills the process if that happens off the main thread,
    # which is where Slack questions run.
    matplotlib.use("Agg", force=True)
    pai.config.set(
        {
            "llm": LiteLLM(model=LLM_MODEL),
            # PandasAI's file log (pandasai.log) times out inside the OneDrive
            # folder and would keep generated code and sample rows on disk.
            "save_logs": False,
        }
    )
    # In-memory checkpoints: per-thread history for follow-ups and room for
    # human hand-off (interrupt). Lost on restart and not shared between
    # processes; a durable checkpointer needs a writable store, never the
    # read-only company database.
    datasets = load_datasets()
    by_name = {df.schema.name: df for df in datasets}
    # The Interpreter's LLM check reads the semantic layer to label questions
    # and pick the tables the Engine needs.
    classifier = Classifier(
        model=LLM_MODEL,
        semantic_summary=build_semantic_summary(datasets),
        table_names=list(by_name),
        today=today,
    )
    return build_graph(
        by_name,
        classifier,
        output_guard=output_guard(),
        contact=data_contact(),
        checkpointer=InMemorySaver(),
        today=today,
    )


def main() -> None:
    """Run Setup, then answer Slack questions until stopped (Ctrl+C)."""
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    # PandasAI logs each question, its full prompt and sample rows at INFO.
    # Logs must never carry questions, answers or data.
    logging.getLogger("pandasai").setLevel(logging.WARNING)
    graph = setup()
    check_env(SLACK_ENV_VARS)
    app = create_app(graph, os.environ["SLACK_BOT_TOKEN"])
    start(app, os.environ["SLACK_APP_TOKEN"])


if __name__ == "__main__":
    main()
