FROM python:3.13-slim

WORKDIR /app

RUN groupadd --system app \
    && useradd --system --gid app app \
    && install -d -o app -g app /app/data

COPY parser.py server.py store.py ./
COPY public/ ./public/

USER app
EXPOSE 3000

CMD ["python", "-B", "-u", "server.py", "--host", "0.0.0.0", "--port", "3000"]
