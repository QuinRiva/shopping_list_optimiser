FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 TZ=Australia/Sydney
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY shopping shopping
COPY scripts scripts
COPY tests tests
USER 1000:1000
CMD ["python", "-m", "shopping.main"]
