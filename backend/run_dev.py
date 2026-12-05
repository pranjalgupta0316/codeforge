"""Local development entry point: applies migrations, then serves the API with reload.

Runs from this directory so the default SQLite path and .env file resolve here.
"""

import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
os.chdir(HERE)
subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], check=True)  # noqa: S603
sys.exit(subprocess.call([sys.executable, "-m", "uvicorn", "app.main:app", "--reload", "--port", os.environ.get("PORT", "8000")]))  # noqa: S603
