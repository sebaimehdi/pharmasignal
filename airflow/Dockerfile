# Image Airflow de PharmaSignal
# - Airflow 3.1.3 officiel (Python 3.11)
# - dépendances de PharmaSignal installées avec les contraintes d'Airflow
# - dbt installé dans un environnement SÉPARÉ (/opt/dbt-venv) : ses dépendances
#   entrent en conflit avec celles d'Airflow. Les tâches l'appellent via DBT_BIN.
# Le code du projet n'est PAS copié : il est monté en volume (/opt/pharmasignal),
# donc une modification du code ou d'un DAG est prise en compte sans reconstruire l'image.
FROM apache/airflow:3.1.3-python3.11

USER root
RUN python -m venv /opt/dbt-venv \
 && /opt/dbt-venv/bin/pip install --no-cache-dir "dbt-postgres>=1.9,<1.11" \
 && chown -R airflow: /opt/dbt-venv
USER airflow

RUN pip install --no-cache-dir \
      --constraint "https://raw.githubusercontent.com/apache/airflow/constraints-3.1.3/constraints-3.11.txt" \
      requests pyyaml python-dotenv minio beautifulsoup4 pypdf "qdrant-client>=1.12" \
 && pip install --no-cache-dir "psycopg[binary]>=3.1"

ENV PYTHONPATH=/opt/pharmasignal/src \
    DBT_BIN=/opt/dbt-venv/bin/dbt
