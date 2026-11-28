# 栖岬双实例镜像。无第三方依赖，只需 Python 3.11+ 与包本身。
FROM python:3.11-slim

RUN useradd --system --uid 10001 --create-home --shell /usr/sbin/nologin perchcape
WORKDIR /opt/perchcape
COPY perchcape /opt/perchcape/perchcape
COPY examples /opt/perchcape/examples
USER 10001:10001
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
EXPOSE 8768 8769
ENTRYPOINT ["python3", "-m", "perchcape"]
