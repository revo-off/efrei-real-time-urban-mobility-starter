# Contexte de build = racine du dépôt (le pipeline réutilise starter/ et database/).
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app

COPY data_pipeline/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY starter ./starter
COPY data_pipeline ./data_pipeline
COPY database/cassandra ./database/cassandra

RUN useradd --create-home app
USER app

CMD ["python", "-m", "data_pipeline"]
