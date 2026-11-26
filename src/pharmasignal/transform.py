"""Lance les transformations dbt (bronze -> silver -> gold) avec la configuration du fichier .env.

dbt ne lit pas le fichier .env lui-même : ce lanceur le charge, puis exécute dbt.

Usage :
    python -m pharmasignal.transform            # dbt build : modèles + tests qualité
    python -m pharmasignal.transform run        # modèles seulement
    python -m pharmasignal.transform test       # tests seulement
    python -m pharmasignal.transform docs       # génère et ouvre la documentation dbt
"""
from __future__ import annotations

import os
import subprocess
import sys

from dotenv import load_dotenv

from pharmasignal.config import ROOT

DBT_DIR = ROOT / "dbt"


def dbt(*args: str) -> int:
    load_dotenv(ROOT / ".env")
    # Dans le conteneur Airflow, dbt est installé dans un environnement séparé (DBT_BIN)
    cmd = [os.getenv("DBT_BIN", "dbt"), *args, "--project-dir", str(DBT_DIR), "--profiles-dir", str(DBT_DIR)]
    return subprocess.call(cmd)


def main() -> None:
    action = sys.argv[1] if len(sys.argv) > 1 else "build"
    if action == "docs":
        code = dbt("docs", "generate")
        if code == 0:
            code = dbt("docs", "serve", "--port", "8081")
    else:
        code = dbt(action, *sys.argv[2:])
    sys.exit(code)


if __name__ == "__main__":
    main()
