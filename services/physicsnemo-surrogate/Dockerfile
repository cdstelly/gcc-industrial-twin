# Phase 2 GCP NVIDIA L4 (24 GB VRAM) CUDA Surrogate Service
# Uses official NVIDIA PhysicsNeMo container (PyTorch + CUDA + DoMINO/Transolver/MeshGraphNet)
FROM nvcr.io/nvidia/physicsnemo/physicsnemo:25.08

WORKDIR /app
RUN pip install --no-cache-dir fastapi uvicorn pydantic
COPY main.py /app/main.py

EXPOSE 8092
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8092"]
