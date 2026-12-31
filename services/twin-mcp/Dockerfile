FROM python:3.12-slim

WORKDIR /app

COPY services/twin-mcp/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY shared /app/shared
COPY services/twin-mcp /app/

EXPOSE 8096
CMD ["python", "server.py"]
