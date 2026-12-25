"""Entry point. Settings that must be in place before the product is imported go here."""

import os
import sys

# Keep evaluation traffic out of the owner's tracing account.
for _name in ("LANGCHAIN_TRACING_V2", "LANGSMITH_TRACING", "LANGSMITH_TRACING_V2"):
    os.environ[_name] = "false"
os.environ.setdefault("LOG_LEVEL", "WARNING")

from evals.cli import main  # noqa: E402

sys.exit(main())
