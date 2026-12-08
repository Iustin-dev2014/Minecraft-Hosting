FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UMN_FINANCE_HOST=0.0.0.0 UMN_FINANCE_PORT=8787
WORKDIR /app
COPY app.py dashboard.html ./
RUN useradd --system --uid 10001 umn && mkdir -p /data && chown -R umn:umn /app /data
USER umn
ENV UMN_FINANCE_DB=/data/umn-finance.sqlite3
EXPOSE 8787
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8787/health',timeout=2)"
CMD ["python","app.py"]
