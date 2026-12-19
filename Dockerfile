FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 FLASK_APP=hub HUB_DATA=/data
RUN useradd --create-home --uid 10001 hub && mkdir /data && chown hub /data
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY . .
USER hub
EXPOSE 8000
CMD ["gunicorn", "-w", "1", "--threads", "8", "--timeout", "300", "--bind", "0.0.0.0:8000", "hub:create_app()"]
