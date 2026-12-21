# ict-nieuwsbot als container.
#
# Bouwen:  docker build -t ict-nieuwsbot .
# Draaien: docker run --rm --env-file .env \
#            -v nieuwsbot-data:/app/data -v nieuwsbot-logs:/app/logs \
#            ict-nieuwsbot run --frequency daily
#
# Geheimen komen via --env-file binnen en staan nooit in de image.
# data/ (geheugen + runs) moet een volume zijn, anders begint elke run leeg.

FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TZ=Europe/Amsterdam

# tzdata: titeldatum en "één bericht per dag" gebruiken de lokale tijd.
RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 1000 bot

WORKDIR /app

# Eerst de vastgezette afhankelijkheden (goed te cachen), dan de code.
COPY requirements.lock ./
RUN pip install -r requirements.lock

COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-deps . && rm -rf build src/*.egg-info

COPY config ./config
COPY prompts ./prompts

RUN mkdir -p data logs output && chown bot:bot data logs output
USER bot

VOLUME ["/app/data", "/app/logs", "/app/output"]

ENTRYPOINT ["nieuwsbot"]
CMD ["run"]
