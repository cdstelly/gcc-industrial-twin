"""Compiles `delayed_coker.c` into a standards-compliant FMI 2.0 `.fmu` archive."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

MODEL_ID = "DelayedCokerDrum"
GUID = "{gcc-delayed-coker-drum-fmi2-2027}"

MODEL_DESCRIPTION_XML = f"""<?xml version="1.0" encoding="UTF-8"?>
<fmiModelDescription
  fmiVersion="2.0"
  modelName="{MODEL_ID}"
  guid="{GUID}"
  description="Delayed Coker Drum Bed, Neutron Foamover &amp; Blowdown Hydraulics (3-State RK4 FMI 2.0)"
  variableNamingConvention="structured">
  <CoSimulation
    modelIdentifier="{MODEL_ID}"
    canHandleVariableCommunicationStepSize="true"
    canBeInstantiatedOnlyOncePerProcess="false"/>
  <ModelVariables>
    <ScalarVariable name="resid_feed_kbpd" valueReference="0" causality="input" variability="continuous"><Real start="127.6"/></ScalarVariable>
    <ScalarVariable name="furnace_cot_c" valueReference="1" causality="input" variability="continuous"><Real start="496.0"/></ScalarVariable>
    <ScalarVariable name="antifoam_pct" valueReference="2" causality="input" variability="continuous"><Real start="85.0"/></ScalarVariable>
    <ScalarVariable name="drum_press_bar" valueReference="3" causality="input" variability="continuous"><Real start="2.4"/></ScalarVariable>
    <ScalarVariable name="foamover_fault_flag" valueReference="4" causality="input" variability="continuous"><Real start="0.0"/></ScalarVariable>
    <ScalarVariable name="ambient_temp_k" valueReference="5" causality="input" variability="continuous"><Real start="299.0"/></ScalarVariable>
    <ScalarVariable name="online_flag" valueReference="6" causality="input" variability="continuous"><Real start="1.0"/></ScalarVariable>
    <ScalarVariable name="drum_coke_level_pct" valueReference="10" causality="output" variability="continuous"><Real/></ScalarVariable>
    <ScalarVariable name="foam_height_pct" valueReference="11" causality="output" variability="continuous"><Real/></ScalarVariable>
    <ScalarVariable name="overhead_vapor_c" valueReference="12" causality="output" variability="continuous"><Real/></ScalarVariable>
    <ScalarVariable name="gasoil_yield_pct" valueReference="13" causality="output" variability="continuous"><Real/></ScalarVariable>
    <ScalarVariable name="coke_yield_pct" valueReference="14" causality="output" variability="continuous"><Real/></ScalarVariable>
    <ScalarVariable name="blowdown_relief_mscfh" valueReference="15" causality="output" variability="continuous"><Real/></ScalarVariable>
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
    src = Path(__file__).parent / "delayed_coker.c"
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
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/app/fmus/DelayedCokerDrum.fmu")
    build_fmu(target)
