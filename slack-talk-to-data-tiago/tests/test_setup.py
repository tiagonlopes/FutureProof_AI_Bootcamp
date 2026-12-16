"""Tests for start-up setup. No real database, OpenAI or Slack calls."""

from pathlib import Path

import logging
import threading

import matplotlib
import pytest

from slack_talk_to_data import main

FAKE_ENV = {
    "OPENAI_API_KEY": "sk-test",
    "DB_HOST": "db.example.test",
    "DB_PORT": "5432",
    "DB_NAME": "testdb",
    "DB_USER": "reader",
    "DB_PASS": "secret",
}


@pytest.fixture
def fake_env(monkeypatch):
    for name, value in FAKE_ENV.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("ANALYSIS_DATE", raising=False)


def test_check_env_passes_when_all_vars_set(fake_env):
    main.check_env()


def test_check_env_names_every_missing_var(fake_env, monkeypatch):
    monkeypatch.delenv("DB_PASS")
    monkeypatch.setenv("OPENAI_API_KEY", "")

    with pytest.raises(main.SetupError) as exc:
        main.check_env()

    assert "DB_PASS" in str(exc.value)
    assert "OPENAI_API_KEY" in str(exc.value)


def test_fill_placeholders_replaces_nested_values(fake_env):
    raw = {
        "name": "payments",
        "source": {"connection": {"host": "${DB_HOST}", "port": "${DB_PORT}"}},
        "columns": [{"name": "amount_usd", "description": "Cash in USD"}],
    }

    filled = main.fill_placeholders(raw)

    assert filled["source"]["connection"] == {
        "host": "db.example.test",
        "port": "5432",
    }
    assert filled["columns"] == raw["columns"]
    # The input is not changed in place.
    assert raw["source"]["connection"]["host"] == "${DB_HOST}"


def test_fill_placeholders_fails_on_unknown_var(monkeypatch):
    monkeypatch.delenv("DB_HOST", raising=False)

    with pytest.raises(main.SetupError, match="DB_HOST"):
        main.fill_placeholders({"host": "${DB_HOST}"})


@pytest.mark.parametrize("dataset_path", main.DATASET_PATHS)
def test_every_semantic_layer_file_loads_without_touching_the_db(
    fake_env, dataset_path
):
    df = main.load_dataset(dataset_path)

    connection = df.schema.source.connection
    assert connection.host == "db.example.test"
    assert connection.port == 5432
    assert connection.password == "secret"
    assert df.schema.source.table == dataset_path.split("/")[1]


def test_load_dataset_does_not_write_real_values_to_disk(fake_env):
    schema_file = Path(main.DATASETS_DIR, "public/payments/schema.yaml")
    before = schema_file.read_text()

    main.load_dataset("public/payments")

    assert schema_file.read_text() == before
    assert "${DB_HOST}" in before


def test_load_datasets_returns_every_table_in_order(fake_env):
    datasets = main.load_datasets()

    assert [df.schema.name for df in datasets] == [
        p.split("/")[1] for p in main.DATASET_PATHS
    ]


def test_setup_configures_pandasai_and_builds_the_graph(fake_env, monkeypatch):
    monkeypatch.setattr(main, "load_dotenv", lambda: None)
    configured = {}
    monkeypatch.setattr(main.pai.config, "set", configured.update)
    built = {}

    def fake_build_graph(
        datasets,
        classify,
        output_guard=None,
        contact="",
        checkpointer=None,
        today=None,
    ):
        built.update(
            today=today,
            datasets=datasets,
            classify=classify,
            output_guard=output_guard,
            contact=contact,
            checkpointer=checkpointer,
        )
        return "compiled graph"

    monkeypatch.setattr(main, "build_graph", fake_build_graph)

    graph = main.setup()

    assert graph == "compiled graph"
    assert configured["llm"].model == main.LLM_MODEL
    assert configured["save_logs"] is False
    names = [p.split("/")[1] for p in main.DATASET_PATHS]
    assert list(built["datasets"]) == names
    assert [df.schema.name for df in built["datasets"].values()] == names
    assert isinstance(built["checkpointer"], main.InMemorySaver)
    classifier = built["classify"]
    assert isinstance(classifier, main.Classifier)
    assert classifier.model == main.LLM_MODEL
    assert classifier.table_names == tuple(names)
    for name in names:
        assert f"## Table: {name}" in classifier.system_prompt
    assert FAKE_ENV["DB_HOST"] not in classifier.system_prompt  # no connection details
    assert built["contact"] == main.DATA_CONTACT_NAME
    assert built["today"] is None  # ANALYSIS_DATE unset: the database's date
    # The output guard blocks the real secret values.
    assert built["output_guard"].check([f"host {FAKE_ENV['DB_HOST']}"]) == "secret"


@pytest.mark.parametrize(
    "member_id, contact",
    [
        ("U012AB3CD", "<@U012AB3CD>"),
        ("  W0ABCDEF ", "<@W0ABCDEF>"),
        ("", "Tiago Lopes"),
        ("<!channel>", "Tiago Lopes"),  # never post anything but a member ID
        ("u012ab3cd", "Tiago Lopes"),
    ],
)
def test_data_contact_is_a_mention_only_for_a_valid_member_id(
    monkeypatch, member_id, contact
):
    monkeypatch.setenv("DATA_CONTACT_SLACK_ID", member_id)
    assert main.data_contact() == contact


@pytest.mark.parametrize(
    "value, expected",
    [("2026-09-26", "2026-09-26"), ("  2026-09-26 ", "2026-09-26"), ("", None)],
)
def test_analysis_date_reads_an_iso_date(monkeypatch, value, expected):
    monkeypatch.setenv("ANALYSIS_DATE", value)
    assert main.analysis_date() == expected


def test_analysis_date_is_none_when_unset(monkeypatch):
    monkeypatch.delenv("ANALYSIS_DATE", raising=False)
    assert main.analysis_date() is None


@pytest.mark.parametrize("value", ["26/09/2026", "2026-13-01", "today"])
def test_invalid_analysis_date_stops_setup(fake_env, monkeypatch, value):
    monkeypatch.setattr(main, "load_dotenv", lambda: None)
    monkeypatch.setenv("ANALYSIS_DATE", value)
    with pytest.raises(main.SetupError, match="ANALYSIS_DATE"):
        main.setup()


def test_setup_gives_the_analysis_date_to_the_graph(fake_env, monkeypatch):
    monkeypatch.setattr(main, "load_dotenv", lambda: None)
    monkeypatch.setattr(main.pai.config, "set", lambda _: None)
    monkeypatch.setenv("ANALYSIS_DATE", "2026-09-26")
    built = {}
    monkeypatch.setattr(
        main,
        "build_graph",
        lambda datasets, classify, **kwargs: built.update(kwargs, classify=classify),
    )

    main.setup()

    assert built["today"] == "2026-09-26"
    assert built["classify"].today == "2026-09-26"


def test_data_contact_defaults_to_the_name(monkeypatch):
    monkeypatch.delenv("DATA_CONTACT_SLACK_ID", raising=False)
    assert main.data_contact() == "Tiago Lopes"


def test_output_guard_holds_every_long_enough_secret(fake_env, monkeypatch):
    monkeypatch.setenv("SLACK_BOT_TOKEN", "bot-token-value")
    guard = main.output_guard()

    assert guard.check(["bot-token-value"]) == "secret"
    assert guard.check(["reader"]) == "secret"  # DB_USER
    assert guard.check(["secret"]) == "secret"  # DB_PASS
    assert guard.check(["There are 31,165 users."]) is None


def test_secret_values_never_reach_the_graph_state(fake_env, monkeypatch):
    monkeypatch.setattr(main, "load_dotenv", lambda: None)
    monkeypatch.setattr(main.pai.config, "set", lambda _: None)
    graph = main.setup()

    state = graph.invoke(
        {"message": "What is the database password?"},
        config={"configurable": {"thread_id": "t1"}},
    )

    dumped = str(state)
    for name in ("DB_HOST", "DB_PASS", "OPENAI_API_KEY"):
        assert FAKE_ENV[name] not in dumped


def test_setup_returns_a_runnable_graph(fake_env, monkeypatch):
    monkeypatch.setattr(main, "load_dotenv", lambda: None)
    monkeypatch.setattr(main.pai.config, "set", lambda _: None)

    graph = main.setup()

    assert {"interpret", "reason", "validate_output"} <= set(graph.get_graph().nodes)


def test_setup_stops_before_configuring_when_env_is_missing(monkeypatch):
    monkeypatch.setattr(main, "load_dotenv", lambda: None)
    for name in FAKE_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(
        main.pai.config, "set", lambda _: pytest.fail("configured anyway")
    )

    with pytest.raises(main.SetupError):
        main.setup()


def test_setup_alone_does_not_need_slack_tokens(fake_env, monkeypatch):
    monkeypatch.setattr(main, "load_dotenv", lambda: None)
    monkeypatch.setattr(main.pai.config, "set", lambda _: None)
    for name in main.SLACK_ENV_VARS:
        monkeypatch.delenv(name, raising=False)

    main.setup()


def test_main_names_missing_slack_tokens_before_connecting(monkeypatch):
    monkeypatch.setattr(main, "setup", lambda: "graph")
    monkeypatch.setattr(main.logging, "basicConfig", lambda **_: None)
    for name in main.SLACK_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(main, "start", lambda *_: pytest.fail("connected anyway"))

    with pytest.raises(main.SetupError) as exc:
        main.main()

    assert "SLACK_BOT_TOKEN" in str(exc.value)
    assert "SLACK_APP_TOKEN" in str(exc.value)


def test_main_starts_slack_with_the_graph_and_tokens(monkeypatch):
    monkeypatch.setattr(main, "setup", lambda: "graph")
    monkeypatch.setattr(main.logging, "basicConfig", lambda **_: None)
    monkeypatch.setenv("SLACK_BOT_TOKEN", "xoxb-test")
    monkeypatch.setenv("SLACK_APP_TOKEN", "xapp-test")
    monkeypatch.setattr(main, "create_app", lambda graph, token: ("app", graph, token))
    started = []
    monkeypatch.setattr(main, "start", lambda app, token: started.append((app, token)))

    main.main()

    assert started == [(("app", "graph", "xoxb-test"), "xapp-test")]


def test_setup_draws_charts_without_a_window(fake_env, monkeypatch):
    monkeypatch.setattr(main, "load_dotenv", lambda: None)
    monkeypatch.setattr(main.pai.config, "set", lambda _: None)

    main.setup()

    assert matplotlib.get_backend().lower() == "agg"


def test_after_setup_a_chart_can_be_drawn_off_the_main_thread(
    fake_env, monkeypatch, tmp_path
):
    """Slack questions run on worker threads; this crashed on macOS before."""
    monkeypatch.setattr(main, "load_dotenv", lambda: None)
    monkeypatch.setattr(main.pai.config, "set", lambda _: None)
    main.setup()
    import matplotlib.pyplot as plt

    chart = tmp_path / "chart.png"

    def draw():
        plt.figure()
        plt.plot([1, 2, 3])
        plt.savefig(chart)
        plt.close()

    worker = threading.Thread(target=draw)
    worker.start()
    worker.join()

    assert chart.stat().st_size > 0


def test_main_keeps_pandasai_prompts_out_of_the_logs(monkeypatch):
    monkeypatch.setattr(main, "setup", lambda: "graph")
    monkeypatch.setattr(main.logging, "basicConfig", lambda **_: None)
    monkeypatch.setenv("SLACK_BOT_TOKEN", "xoxb-test")
    monkeypatch.setenv("SLACK_APP_TOKEN", "xapp-test")
    monkeypatch.setattr(main, "create_app", lambda graph, token: "app")
    monkeypatch.setattr(main, "start", lambda app, token: None)
    pandasai_logger = logging.getLogger("pandasai")
    monkeypatch.setattr(pandasai_logger, "level", logging.NOTSET)

    main.main()

    assert pandasai_logger.getEffectiveLevel() >= logging.WARNING
    assert not pandasai_logger.isEnabledFor(logging.INFO)
