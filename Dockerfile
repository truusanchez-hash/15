FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# datos persistitiveles (Railway Volume en /data)
ENV STATE_FILE=/data/state.json

CMD ["python", "main.py"]