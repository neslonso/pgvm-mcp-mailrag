FROM python:3.12-slim

WORKDIR /app

COPY shared/ /tmp/shared/
RUN pip install --no-cache-dir /tmp/shared/ && rm -rf /tmp/shared/

COPY indexer/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY indexer/ /app/

RUN mkdir -p /app/state

CMD ["python", "main.py"]
