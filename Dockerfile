FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY mailbot/ /app/mailbot/
USER 1000:1000
CMD ["python", "-m", "mailbot"]
