
FROM docker.m.daocloud.io/python:3.11-slim
WORKDIR /app

COPY . .

RUN pip install flask --index-url https://pypi.tuna.tsinghua.edu.cn/simple

EXPOSE 8000
CMD ["python", "backend/app.py"]
