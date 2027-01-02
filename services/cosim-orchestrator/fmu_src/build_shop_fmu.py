"""Compiles `shop_oligomer.c` into a standards-compliant FMI 2.0 `.fmu` archive."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

MODEL_ID = "SHOPOligomerReactor"
GUID = "{gcc-shell-shop-ao4-fmi2-2027}"

MODEL_DESCRIPTION_XML = f"""<?xml version="1.0" encoding="UTF-8"?>
<fmiModelDescription
  fmiVersion="2.0"
  modelName="{MODEL_ID}"
  guid="{GUID}"
  description="Shell Geismar 425 kt/yr SHOP Alpha Olefins Oligomerization Reactor (3-State RK4 FMI 2.0)"
  variableNamingConvention="structured">
  <CoSimulation
    modelIdentifier="{MODEL_ID}"
    canHandleVariableCommunicationStepSize="true"
    canBeInstantiatedOnlyOncePerProcess="false"/>
  <ModelVariables>
    <ScalarVariable name="ethylene_feed_th" valueReference="0" causality="input" variability="continuous"><Real start="52.0"/></ScalarVariable>
    <ScalarVariable name="cw_flow_pct" valueReference="1" causality="input" variability="continuous"><Real start="92.0"/></ScalarVariable>
    <ScalarVariable name="recycle_comp_pct" valueReference="2" causality="input" variability="continuous"><Real start="88.0"/></ScalarVariable>
    <ScalarVariable name="hx_fouling_rf" valueReference="3" causality="input" variability="continuous"><Real start="0.0003"/></ScalarVariable>
    <ScalarVariable name="exotherm_fault_flag" valueReference="4" causality="input" variability="continuous"><Real start="0.0"/></ScalarVariable>
    <ScalarVariable name="cw_supply_c" valueReference="5" causality="input" variability="continuous"><Real start="28.5"/></ScalarVariable>
    <ScalarVariable name="online_flag" valueReference="6" causality="input" variability="continuous"><Real start="1.0"/></ScalarVariable>
    <ScalarVariable name="rx_temp_c" valueReference="10" causality="output" variability="continuous"><Real/></ScalarVariable>
    <ScalarVariable name="rx_press_bar" valueReference="11" causality="output" variability="continuous"><Real/></ScalarVariable>
    <ScalarVariable name="schulz_flory_k" valueReference="12" causality="output" variability="continuous"><Real/></ScalarVariable>
    <ScalarVariable name="c10_c14_selectivity_pct" valueReference="13" causality="output" variability="continuous"><Real/></ScalarVariable>
    <ScalarVariable name="lao_prod_th" valueReference="14" causality="output" variability="continuous"><Real/></ScalarVariable>
    <ScalarVariable name="relief_mscfh" valueReference="15" causality="output" variability="continuous"><Real/></ScalarVariable>
  </ModelVariables>
  <ModelStructure>
    <Outputs>
      <Unknown index="8"/><Unknown index="9"/><Unknown index="10"/>
      <Unknown index="11"/><Unknown index="12"/><Unknown index="13"/>
    </Outputs>
  </ModelStructure>
</fmiModelDescription>
"""


def build_fmu(out_path: Path):
    src = Path(__file__).parent / "shop_oligomer.c"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        so_path = Path(tmp) / f"{MODEL_ID}.so"
        subprocess.run(["gcc", "-O2", "-shared", "-fPIC", str(src), "-o", str(so_path), "-lm"], check=True)
        with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("modelDescription.xml", MODEL_DESCRIPTION_XML)
            zf.write(so_path, f"binaries/linux64/{MODEL_ID}.so")
            zf.write(so_path, f"binaries/aarch64-linux/{MODEL_ID}.so")
    print(f"Built native FMI 2.0 FMU: {out_path} ({out_path.stat().st_size} bytes)")


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/app/fmus/SHOPOligomerReactor.fmu")
    build_fmu(target)
