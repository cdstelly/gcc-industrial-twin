/*
 * Gulf Coast Cyber — Native FMI 2.0 Co-Simulation FMU: VPS-5 Mega-CDU Fired Heater & Column
 *
 * Implements standard FMI 2.0 Co-Simulation C ABI (fmi2Instantiate, fmi2SetReal,
 * fmi2GetReal, fmi2DoStep, fmi2Reset, fmi2FreeInstance) with internal RK4 integration
 * of:
 *   1. Radiant firebox coil fluid energy balance (SI: W, kg/s, J/(kg*K), K)
 *   2. Tube-wall metal skin thermal inertia ODE (fouling degrades internal film coeff)
 *   3. Atmospheric column flash-zone temperature & overhead pressure lag ODEs
 *
 * Compiled via gcc -O2 -shared -fPIC for the container's native arch (arm64 or amd64)
 * and executed directly by FMPy (`FMU2Slave.doStep`).
 */

#include <math.h>
#include <stdlib.h>
#include <string.h>

typedef void* fmi2Component;
typedef void* fmi2ComponentEnvironment;
typedef unsigned int fmi2ValueReference;
typedef double fmi2Real;
typedef int fmi2Integer;
typedef int fmi2Boolean;
typedef const char* fmi2String;

typedef enum {
    fmi2OK = 0,
    fmi2Warning = 1,
    fmi2Discard = 2,
    fmi2Error = 3,
    fmi2Fatal = 4,
    fmi2Pending = 5
} fmi2Status;

typedef enum {
    fmi2ModelExchange = 0,
    fmi2CoSimulation = 1
} fmi2Type;

typedef struct {
    void (*logger)(fmi2ComponentEnvironment, fmi2String, fmi2Status, fmi2String, fmi2String, ...);
    void* (*allocateMemory)(size_t, size_t);
    void (*freeMemory)(void*);
    void (*stepFinished)(fmi2ComponentEnvironment, fmi2Status);
    fmi2ComponentEnvironment componentEnvironment;
} fmi2CallbackFunctions;

typedef struct {
    /* Inputs (VR 0..6) */
    double crude_mdot_kg_s;
    double crude_cp_j_kg_k;
    double inlet_temp_k;
    double target_outlet_k;
    double fouling_factor;
    double ambient_temp_k;
    double online_flag;

    /* Integrated continuous states / Outputs (VR 10..15) */
    double coil_out_k;
    double tube_skin_k;
    double duty_mw;
    double col_flash_k;
    double col_press_bar;
    double thermal_eff;
} VPS5State;

static double clampd(double v, double lo, double hi) {
    if (v < lo) return lo;
    if (v > hi) return hi;
    return v;
}

static void init_defaults(VPS5State* s) {
    s->crude_mdot_kg_s = 518.0;
    s->crude_cp_j_kg_k = 2150.0;
    s->inlet_temp_k = 503.0;
    s->target_outlet_k = 635.4;
    s->fouling_factor = 0.08;
    s->ambient_temp_k = 295.37;
    s->online_flag = 1.0;

    s->coil_out_k = 635.0;
    s->tube_skin_k = 672.0;
    s->duty_mw = 148.0;
    s->col_flash_k = 630.0;
    s->col_press_bar = 2.48;
    s->thermal_eff = 0.84;
}

static void derivs(
    const VPS5State* s,
    const double y[4],
    double dy[4],
    double* out_duty_mw,
    double* out_eff
) {
    double t_coil = y[0];
    double t_skin = y[1];
    double t_flash = y[2];
    double p_col = y[3];

    double online = (s->online_flag >= 0.5 && s->crude_mdot_kg_s > 1.0) ? 1.0 : 0.0;
    double mdot = s->crude_mdot_kg_s > 0.0 ? s->crude_mdot_kg_s : 0.0;
    double cp = clampd(s->crude_cp_j_kg_k, 1200.0, 4500.0);
    double foul = clampd(s->fouling_factor, 0.0, 0.85);
    double t_amb = clampd(s->ambient_temp_k, 240.0, 340.0);
    double t_in = clampd(s->inlet_temp_k, t_amb, 620.0);

    /* Thermal capacities (SI J/K) for 325k BPCD mega-CDU heater + column flash zone */
    const double C_coil = 3.8e8;   /* Fluid + inner coil mass (~380 MJ/K) */
    const double C_tube = 1.4e8;   /* Radiant alloy tube bank mass (~140 MJ/K) */

    /* Effective film heat-transfer conductance degraded by coke/salt fouling */
    double ua_film = (3.9e6) * (1.0 - 0.52 * foul); /* W/K */
    double eff = clampd(0.86 - 0.14 * foul, 0.62, 0.90);

    double q_fired_w = 0.0;
    if (online > 0.5) {
        double q_ss = mdot * cp * fmax(0.0, s->target_outlet_k - t_in);
        double err_k = s->target_outlet_k - t_coil;
        /* Proportional fuel-gas burner control around steady duty */
        double q_abs_target = clampd(q_ss + 2.8e6 * err_k, 0.0, 2.8e8);
        q_fired_w = q_abs_target / eff;
    }

    double q_rad_to_tube = q_fired_w * eff;
    double q_tube_to_fluid = ua_film * (t_skin - t_coil);
    double q_process_w = online > 0.5 ? (mdot * cp * (t_coil - t_in)) : 0.0;
    double q_stack_loss_w = 2.2e4 * (t_coil - t_amb);
    double q_tube_loss_w = 1.6e4 * (t_skin - t_amb);

    /* dT_coil/dt and dT_skin/dt */
    dy[0] = (q_tube_to_fluid - q_process_w - q_stack_loss_w) / C_coil;
    dy[1] = (q_rad_to_tube - q_tube_to_fluid - q_tube_loss_w) / C_tube;

    /* Column flash zone thermal lag (tau ~ 420 s) & pressure response (tau ~ 180 s) */
    double t_flash_target = online > 0.5 ? (t_coil - 5.0) : t_amb;
    dy[2] = (t_flash_target - t_flash) / 420.0;

    double p_target = online > 0.5
        ? clampd(1.013 + 1.46 * (mdot / 518.0) + 0.014 * fmax(0.0, t_flash - 600.0), 1.013, 5.2)
        : 1.013;
    dy[3] = (p_target - p_col) / 180.0;

    if (out_duty_mw) *out_duty_mw = q_fired_w / 1.0e6;
    if (out_eff) *out_eff = eff;
}

/* ==================== FMI 2.0 C ABI EXPORTS ==================== */

fmi2String fmi2GetTypesPlatform(void) { return "default"; }
fmi2String fmi2GetVersion(void) { return "2.0"; }

fmi2Component fmi2Instantiate(
    fmi2String instanceName,
    fmi2Type fmuType,
    fmi2String fmuGUID,
    fmi2String fmuResourceLocation,
    const fmi2CallbackFunctions* functions,
    fmi2Boolean visible,
    fmi2Boolean loggingOn
) {
    (void)instanceName; (void)fmuType; (void)fmuGUID;
    (void)fmuResourceLocation; (void)functions; (void)visible; (void)loggingOn;
    VPS5State* s = (VPS5State*)calloc(1, sizeof(VPS5State));
    if (!s) return NULL;
    init_defaults(s);
    return (fmi2Component)s;
}

void fmi2FreeInstance(fmi2Component c) {
    if (c) free(c);
}

fmi2Status fmi2SetDebugLogging(fmi2Component c, fmi2Boolean loggingOn, size_t nCategories, const fmi2String categories[]) {
    (void)c; (void)loggingOn; (void)nCategories; (void)categories;
    return fmi2OK;
}

fmi2Status fmi2SetupExperiment(fmi2Component c, fmi2Boolean tolDefined, fmi2Real tol, fmi2Real startTime, fmi2Boolean stopDefined, fmi2Real stopTime) {
    (void)c; (void)tolDefined; (void)tol; (void)startTime; (void)stopDefined; (void)stopTime;
    return fmi2OK;
}

fmi2Status fmi2EnterInitializationMode(fmi2Component c) { (void)c; return fmi2OK; }
fmi2Status fmi2ExitInitializationMode(fmi2Component c) { (void)c; return fmi2OK; }
fmi2Status fmi2Terminate(fmi2Component c) { (void)c; return fmi2OK; }

fmi2Status fmi2Reset(fmi2Component c) {
    if (!c) return fmi2Error;
    init_defaults((VPS5State*)c);
    return fmi2OK;
}

fmi2Status fmi2SetReal(fmi2Component c, const fmi2ValueReference vr[], size_t nvr, const fmi2Real value[]) {
    if (!c) return fmi2Error;
    VPS5State* s = (VPS5State*)c;
    for (size_t i = 0; i < nvr; ++i) {
        switch (vr[i]) {
            case 0: s->crude_mdot_kg_s = value[i]; break;
            case 1: s->crude_cp_j_kg_k = value[i]; break;
            case 2: s->inlet_temp_k = value[i]; break;
            case 3: s->target_outlet_k = value[i]; break;
            case 4: s->fouling_factor = value[i]; break;
            case 5: s->ambient_temp_k = value[i]; break;
            case 6: s->online_flag = value[i]; break;
            default: break;
        }
    }
    return fmi2OK;
}

fmi2Status fmi2GetReal(fmi2Component c, const fmi2ValueReference vr[], size_t nvr, fmi2Real value[]) {
    if (!c) return fmi2Error;
    VPS5State* s = (VPS5State*)c;
    for (size_t i = 0; i < nvr; ++i) {
        switch (vr[i]) {
            case 0: value[i] = s->crude_mdot_kg_s; break;
            case 1: value[i] = s->crude_cp_j_kg_k; break;
            case 2: value[i] = s->inlet_temp_k; break;
            case 3: value[i] = s->target_outlet_k; break;
            case 4: value[i] = s->fouling_factor; break;
            case 5: value[i] = s->ambient_temp_k; break;
            case 6: value[i] = s->online_flag; break;
            case 10: value[i] = s->coil_out_k; break;
            case 11: value[i] = s->tube_skin_k; break;
            case 12: value[i] = s->duty_mw; break;
            case 13: value[i] = s->col_flash_k; break;
            case 14: value[i] = s->col_press_bar; break;
            case 15: value[i] = s->thermal_eff; break;
            default: value[i] = 0.0; break;
        }
    }
    return fmi2OK;
}

fmi2Status fmi2DoStep(
    fmi2Component c,
    fmi2Real currentCommunicationPoint,
    fmi2Real communicationStepSize,
    fmi2Boolean noSetFMUStatePriorToCurrentPoint
) {
    (void)currentCommunicationPoint;
    (void)noSetFMUStatePriorToCurrentPoint;
    if (!c) return fmi2Error;
    VPS5State* s = (VPS5State*)c;

    double y[4] = { s->coil_out_k, s->tube_skin_k, s->col_flash_k, s->col_press_bar };
    double duty_mw = s->duty_mw;
    double eff = s->thermal_eff;

    if (communicationStepSize <= 0.0) {
        double tmp[4];
        derivs(s, y, tmp, &duty_mw, &eff);
        s->duty_mw = duty_mw;
        s->thermal_eff = eff;
        return fmi2OK;
    }

    /* Adaptive RK4 sub-stepping (h <= 5.0 s guarantees thermal stiffness stability) */
    int n_sub = (int)ceil(communicationStepSize / 5.0);
    if (n_sub < 1) n_sub = 1;
    if (n_sub > 2000) n_sub = 2000;
    double h = communicationStepSize / (double)n_sub;

    for (int step = 0; step < n_sub; ++step) {
        double k1[4], k2[4], k3[4], k4[4], yt[4];
        derivs(s, y, k1, &duty_mw, &eff);
        for (int j = 0; j < 4; ++j) yt[j] = y[j] + 0.5 * h * k1[j];
        derivs(s, yt, k2, NULL, NULL);
        for (int j = 0; j < 4; ++j) yt[j] = y[j] + 0.5 * h * k2[j];
        derivs(s, yt, k3, NULL, NULL);
        for (int j = 0; j < 4; ++j) yt[j] = y[j] + h * k3[j];
        derivs(s, yt, k4, NULL, NULL);
        for (int j = 0; j < 4; ++j) {
            y[j] += (h / 6.0) * (k1[j] + 2.0 * k2[j] + 2.0 * k3[j] + k4[j]);
        }
        y[0] = clampd(y[0], 250.0, 920.0);
        y[1] = clampd(y[1], 250.0, 1150.0);
        y[2] = clampd(y[2], 250.0, 900.0);
        y[3] = clampd(y[3], 1.0, 6.0);
    }

    s->coil_out_k = y[0];
    s->tube_skin_k = y[1];
    s->col_flash_k = y[2];
    s->col_press_bar = y[3];
    s->duty_mw = duty_mw;
    s->thermal_eff = eff;
    return fmi2OK;
}

/* Remaining standard FMI 2.0 Co-Simulation ABI symbols required by FMPy ctypes loader */
fmi2Status fmi2CancelStep(fmi2Component c) { (void)c; return fmi2OK; }
fmi2Status fmi2SetInteger(fmi2Component c, const fmi2ValueReference vr[], size_t nvr, const fmi2Integer v[]) { (void)c;(void)vr;(void)nvr;(void)v; return fmi2OK; }
fmi2Status fmi2GetInteger(fmi2Component c, const fmi2ValueReference vr[], size_t nvr, fmi2Integer v[]) { (void)c;(void)vr;(void)nvr;(void)v; return fmi2OK; }
fmi2Status fmi2SetBoolean(fmi2Component c, const fmi2ValueReference vr[], size_t nvr, const fmi2Boolean v[]) { (void)c;(void)vr;(void)nvr;(void)v; return fmi2OK; }
fmi2Status fmi2GetBoolean(fmi2Component c, const fmi2ValueReference vr[], size_t nvr, fmi2Boolean v[]) { (void)c;(void)vr;(void)nvr;(void)v; return fmi2OK; }
fmi2Status fmi2SetString(fmi2Component c, const fmi2ValueReference vr[], size_t nvr, const fmi2String v[]) { (void)c;(void)vr;(void)nvr;(void)v; return fmi2OK; }
fmi2Status fmi2GetString(fmi2Component c, const fmi2ValueReference vr[], size_t nvr, fmi2String v[]) { (void)c;(void)vr;(void)nvr;(void)v; return fmi2OK; }
fmi2Status fmi2SetRealInputDerivatives(fmi2Component c, const fmi2ValueReference vr[], size_t nvr, const fmi2Integer o[], const fmi2Real v[]) { (void)c;(void)vr;(void)nvr;(void)o;(void)v; return fmi2OK; }
fmi2Status fmi2GetRealOutputDerivatives(fmi2Component c, const fmi2ValueReference vr[], size_t nvr, const fmi2Integer o[], fmi2Real v[]) { (void)c;(void)vr;(void)nvr;(void)o;(void)v; return fmi2OK; }
fmi2Status fmi2GetStatus(fmi2Component c, int s, fmi2Status* v) { (void)c;(void)s; if(v)*v=fmi2OK; return fmi2OK; }
fmi2Status fmi2GetRealStatus(fmi2Component c, int s, fmi2Real* v) { (void)c;(void)s; if(v)*v=0.0; return fmi2OK; }
fmi2Status fmi2GetIntegerStatus(fmi2Component c, int s, fmi2Integer* v) { (void)c;(void)s; if(v)*v=0; return fmi2OK; }
fmi2Status fmi2GetBooleanStatus(fmi2Component c, int s, fmi2Boolean* v) { (void)c;(void)s; if(v)*v=0; return fmi2OK; }
fmi2Status fmi2GetStringStatus(fmi2Component c, int s, fmi2String* v) { (void)c;(void)s; if(v)*v=""; return fmi2OK; }
fmi2Status fmi2GetFMUstate(fmi2Component c, void** s) { (void)c;(void)s; return fmi2Error; }
fmi2Status fmi2SetFMUstate(fmi2Component c, void* s) { (void)c;(void)s; return fmi2Error; }
fmi2Status fmi2FreeFMUstate(fmi2Component c, void** s) { (void)c;(void)s; return fmi2OK; }
fmi2Status fmi2SerializedFMUstateSize(fmi2Component c, void* s, size_t* n) { (void)c;(void)s;(void)n; return fmi2Error; }
fmi2Status fmi2SerializeFMUstate(fmi2Component c, void* s, char* b, size_t n) { (void)c;(void)s;(void)b;(void)n; return fmi2Error; }
fmi2Status fmi2DeSerializeFMUstate(fmi2Component c, const char* b, size_t n, void** s) { (void)c;(void)b;(void)n;(void)s; return fmi2Error; }
fmi2Status fmi2GetDirectionalDerivative(fmi2Component c, const fmi2ValueReference u[], size_t nu, const fmi2ValueReference k[], size_t nk, const fmi2Real dk[], fmi2Real du[]) { (void)c;(void)u;(void)nu;(void)k;(void)nk;(void)dk;(void)du; return fmi2Error; }
