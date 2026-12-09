FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/app
RUN apt-get update \
    && apt-get install -y --no-install-recommends openssh-client \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
RUN pip install --no-cache-dir \
    "fastapi==0.165.2" "uvicorn==0.38.0" "paramiko==5.1.0" "openpyxl==3.1.5"
COPY simulators ./simulators
RUN mkdir -p /var/lib/tradeflow-sim/ssh /var/lib/tradeflow-sim/files
EXPOSE 4021 4022
CMD ["uvicorn", "simulators.supplier_api.app:app", "--host", "0.0.0.0", "--port", "4021"]
