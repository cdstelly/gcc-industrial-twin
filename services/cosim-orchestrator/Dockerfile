FROM python:3.12-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

COPY services/cosim-orchestrator/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt
RUN pip install --no-cache-dir --only-binary=:all: CoolProp || true

COPY shared /app/shared
COPY services/cosim-orchestrator /app/

RUN mkdir -p /app/data_cache /app/fmus \
    && python /app/fmu_src/build_fmu.py /app/fmus/VPS5HeaterCDU.fmu \
    && python /app/fmu_src/build_eo_fmu.py /app/fmus/EOReactorCSTR.fmu \
    && python /app/fmu_src/build_cracker_fmu.py /app/fmus/EthaneCrackerFurnace.fmu \
    && python /app/fmu_src/build_fccu_fmu.py /app/fmus/FCCURiserRegen.fmu \
    && python /app/fmu_src/build_c3mr_fmu.py /app/fmus/C3MRLiquefaction.fmu \
    && python /app/fmu_src/build_shop_fmu.py /app/fmus/SHOPOligomerReactor.fmu \
    && python /app/fmu_src/build_coker_fmu.py /app/fmus/DelayedCokerDrum.fmu \
    && python /app/fmu_src/build_ldpe_fmu.py /app/fmus/LDPETubularReactor.fmu

EXPOSE 8090
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8090"]
