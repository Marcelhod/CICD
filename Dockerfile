FROM python:3.10-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app/ ./app/

EXPOSE 5000

ENV ENV=production

CMD ["python", "-m", "flask", "run", "--host=0.0.0.0", "--port=5000", "--app=app.app"]