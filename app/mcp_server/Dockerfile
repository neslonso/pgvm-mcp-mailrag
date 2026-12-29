FROM python:3.12-slim

WORKDIR /app

# Exact versions of every package, per ADR-028
COPY constraints.txt /tmp/constraints.txt

COPY shared/ /tmp/shared/
RUN pip install --no-cache-dir -c /tmp/constraints.txt /tmp/shared/ \
    && rm -rf /tmp/shared/

COPY mcp_server/requirements.txt .
RUN pip install --no-cache-dir -c /tmp/constraints.txt -r requirements.txt

COPY mcp_server/ /app/

CMD ["python", "main.py"]
