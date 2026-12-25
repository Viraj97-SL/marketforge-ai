"""Common tools that the first skill list lacked (SPEC-007). Same form as SKILL_TAXONOMY."""

from __future__ import annotations

from typing import Any


def _tools(category: str, *names: str | tuple[str, ...]) -> list[dict[str, Any]]:
    """A name, or a name followed by its other spellings."""
    rows = [(name,) if isinstance(name, str) else name for name in names]
    return [
        {"canonical": first, "aliases": [first.lower(), *others], "category": category}
        for first, *others in rows
    ]


MORE_SKILLS: list[dict[str, Any]] = [
    *_tools(
        "language",
        "TypeScript",
        "JavaScript",
        "Kotlin",
        "Swift",
        "MATLAB",
        "SAS",
        "VBA",
        "kdb+",
        ("Bash", "bash scripting", "shell scripting"),
        ("C#", "c sharp"),
        (".NET", "dotnet", ".net core", "asp.net", "asp.net core"),
        ("Node.js", "nodejs"),
        "React",
    ),
    *_tools(
        "infra",
        "Linux",
        "Helm",
        ("Argo CD", "argocd"),
        "Ansible",
        "Grafana",
        "Prometheus",
        "Datadog",
        "Splunk",
        ("OpenTelemetry", "otel"),
        ("AWS Lambda", "lambda", "lambda functions"),
        ("Amazon EKS", "eks"),
        ("Amazon ECS", "ecs"),
        ("AWS Glue",),
        ("CloudFormation",),
    ),
    *_tools(
        "llm_framework",
        "Haystack",
        "vLLM",
        "Ollama",
        "CrewAI",
        "AutoGen",
        "DSPy",
        "Langfuse",
        "LangSmith",
        "Ragas",
        ("Semantic Kernel",),
        ("MCP", "model context protocol"),
    ),
    *_tools(
        "llm_provider",
        ("Azure OpenAI", "azure openai service"),
        ("Azure AI Search", "azure cognitive search"),
    ),
    *_tools("vector_db", "pgvector"),
    *_tools(
        "ml_library",
        "SciPy",
        "PyMC",
        "Stan",
        ("PyTorch Lightning",),
        "CUDA",
        "librosa",
        "torchaudio",
        ("TensorRT",),
        ("TensorFlow Recommenders",),
    ),
    *_tools("mlops", "Metaflow", "ZenML", "Dagster", "Celery", ("Neptune.ai",), ("ClearML",)),
    *_tools(
        "data_engineering",
        ("Apache Flink", "flink"),
        ("Apache Beam",),
        ("Apache Iceberg", "iceberg"),
        ("Delta Lake",),
        ("Azure Data Factory", "adf"),
        ("Microsoft Fabric",),
        ("Synapse Analytics", "azure synapse"),
        "Trino",
        "DuckDB",
        "SSIS",
        "Informatica",
        ("Dimensional modelling", "dimensional modeling", "kimball"),
    ),
    *_tools(
        "database",
        ("SQL Server", "microsoft sql server"),
        "Oracle",
        "DynamoDB",
        "Neo4j",
        "Cassandra",
        "ClickHouse",
        "InfluxDB",
        ("Cosmos DB", "cosmosdb"),
    ),
    *_tools(
        "visualisation",
        ("Power BI", "powerbi"),
        "Tableau",
        "Looker",
        "Metabase",
        "Streamlit",
        "Gradio",
        ("Seaborn",),
    ),
    *_tools(
        "data_analysis",
        ("Excel", "microsoft excel", "ms excel"),
        ("Jupyter", "jupyter notebooks"),
        "QGIS",
        "GeoPandas",
        ("Dask",),
    ),
    *_tools("computer_vision", ("ROS 2", "ros2"), ("NVIDIA Jetson",), "Open3D"),
]
