FROM python:3.13-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py common.py extensions.py integration.py models.py jwt_filter.py ./
COPY templates ./templates
COPY static ./static

EXPOSE 5004

CMD ["python", "app.py"]
