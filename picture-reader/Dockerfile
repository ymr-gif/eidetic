FROM python:3.11-slim

WORKDIR /reader

COPY requirements.txt .
RUN pip install --no-cache-dir --no-deps -r requirements.txt

COPY fetch_model.py .
RUN python fetch_model.py /models

COPY server.py read.py ./

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 OMP_NUM_THREADS=2 HOME=/tmp

USER 10001:10001

CMD ["python", "server.py"]
