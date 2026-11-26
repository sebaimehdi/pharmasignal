"""Crée la base de métadonnées d'Airflow (« airflow ») dans le PostgreSQL du projet si elle n'existe pas.

Exécuté au démarrage du conteneur Airflow, avant `airflow standalone`.
Attend que PostgreSQL soit prêt (le conteneur peut démarrer avant lui).
"""
import os
import sys
import time

import psycopg

dsn = (f"postgresql://{os.environ['POSTGRES_USER']}:{os.environ['POSTGRES_PASSWORD']}"
       f"@{os.environ['POSTGRES_HOST']}:{os.environ['POSTGRES_PORT']}/{os.environ['POSTGRES_DB']}")

for attempt in range(30):
    try:
        with psycopg.connect(dsn, autocommit=True) as conn:
            if conn.execute("SELECT 1 FROM pg_database WHERE datname = 'airflow'").fetchone():
                print("Base 'airflow' déjà présente")
            else:
                conn.execute("CREATE DATABASE airflow")
                print("Base 'airflow' créée")
        sys.exit(0)
    except psycopg.OperationalError as exc:
        print(f"PostgreSQL pas encore prêt ({attempt + 1}/30) : {exc}")
        time.sleep(2)
sys.exit("PostgreSQL injoignable")
