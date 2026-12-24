FROM python:3.12-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY command_center command_center
COPY web web
COPY examples examples
RUN useradd --system app && mkdir /data && chown app /data
USER app
ENV CC_HOST=0.0.0.0 CC_STATE_DB=/data/state.sqlite CC_INDEX_DIR=/index PYTHONDONTWRITEBYTECODE=1
EXPOSE 8094
CMD ["python", "-m", "command_center.serve"]
