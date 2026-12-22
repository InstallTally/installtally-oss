FROM python:3.13-slim
WORKDIR /app
COPY pyproject.toml README.md requirements.txt ./
COPY src ./src
COPY packages ./packages
RUN pip install --no-cache-dir -r requirements.txt && pip install --no-deps --no-cache-dir .
RUN groupadd --gid 10001 fpmeasure \
    && useradd --uid 10001 --gid fpmeasure --create-home --no-log-init \
       --shell /usr/sbin/nologin fpmeasure \
    && install -d -m 0700 -o fpmeasure -g fpmeasure /data
ENV PYTHONUNBUFFERED=1
USER fpmeasure:fpmeasure
CMD ["fpmeasure-service"]
