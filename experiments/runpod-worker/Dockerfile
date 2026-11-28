FROM pytorch/pytorch:2.8.0-cuda12.8-cudnn9-runtime
WORKDIR /app
ENV PYTHONUNBUFFERED=1 HF_HOME=/tmp/huggingface
# Support either repository-root or Dockerfile-directory build contexts.
COPY . /tmp/build-context
RUN set -eu; if [ -f /tmp/build-context/experiments/runpod-worker/handler.py ]; then src=/tmp/build-context/experiments/runpod-worker; else src=/tmp/build-context; fi; cp "$src/requirements.txt" "$src/handler.py" /app/; rm -rf /tmp/build-context; pip install --no-cache-dir -r /app/requirements.txt; python -c "from transformers import Sam3Model, Sam3Processor; import rasterio, runpod"
CMD ["python","-u","handler.py"]
