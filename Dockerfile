FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir ".[postgres]"
ENV DATABASE_URL=sqlite:////data/prospecthub.db
VOLUME ["/data"]
EXPOSE 8000
# Create the first admin once:  docker compose run --rm app prospecthub init --admin <name>
CMD ["prospecthub", "serve", "--host", "0.0.0.0", "--port", "8000"]
