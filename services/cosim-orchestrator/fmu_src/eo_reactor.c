/*
 * Gulf Coast Cyber — Native FMI 2.0 Co-Simulation FMU: BASF Geismar Silver-Catalyst EO Reactor
 *
 * Implements standard FMI 2.0 Co-Simulation C ABI (fmi2Instantiate, fmi2SetReal,
 * fmi2GetReal, fmi2DoStep, fmi2Reset, fmi2FreeInstance) with internal RK4 integration
 * of an industrial multi-tubular Ethylene Oxide catalytic reactor:
 *   1. Main selective epoxidation:   C2H4 + 0.5 O2 -> C2H4O  (dH = -105 kJ/mol, Ea/R = 8200 K)
 *   2. Total combustion side-rxn:    C2H4 + 3 O2 -> 2 CO2 + 2 H2O (dH = -1323 kJ/mol, Ea/R = 10800 K)
 *   3. Boiling-water cooling jacket & steam-drum thermal balance ODE
 *   4. Reactor operating pressure & thermal runaway dynamics
 *
 * Because Ea2 > Ea1 and |dH2| >> |dH1|, cooling-jacket flow loss or O2 enrichment
 * triggers genuine Arrhenius thermal runaway (> 285 C) unless emergency quench (XV-801)
 * or jacket coolant flow is restored.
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
    double ethylene_feed_kg_s;
    double o2_mol_pct;
    double coolant_flow_frac;
    double fouling_factor;
    double quench_flag;
    double ambient_temp_k;
    double online_flag;

    /* States / Outputs (VR 10..15) */
    double reactor_temp_k;
    double jacket_temp_k;
    double reactor_press_bar;
    double selectivity_pct;
    double exo_duty_mw;
    double eo_prod_t_h;
} EOReactorState;

static double clampd(double v, double lo, double hi) {
    if (v < lo) return lo;
    if (v > hi) return hi;
    return v;
}

static void init_defaults(EOReactorState* s) {
    s->ethylene_feed_kg_s = 10.5;
    s->o2_mol_pct = 7.2;
    s->coolant_flow_frac = 1.0;
    s->fouling_factor = 0.05;
    s->quench_flag = 0.0;
    s->ambient_temp_k = 296.0;
    s->online_flag = 1.0;

    s->reactor_temp_k = 515.15;   /* 242.0 C */
    s->jacket_temp_k = 500.15;    /* 227.0 C */
    s->reactor_press_bar = 18.8;
    s->selectivity_pct = 84.0;
    s->exo_duty_mw = 24.47;
    s->eo_prod_t_h = 42.5;
}

static void derivs(
    const EOReactorState* s,
    const double y[3],
    double dy[3],
    double* out_sel_pct,
    double* out_exo_mw,
    double* out_eo_th
) {
    double t_r = clampd(y[0], 280.0, 665.0);
    double t_j = clampd(y[1], 280.0, 620.0);
    double p_r = clampd(y[2], 1.0, 32.0);

    double online = (s->online_flag >= 0.5 && s->ethylene_feed_kg_s > 0.2) ? 1.0 : 0.0;
    double feed_ratio = clampd(s->ethylene_feed_kg_s / 10.5, 0.0, 1.6);
    double o2_ratio = clampd(s->o2_mol_pct / 7.2, 0.2, 2.2);
    double cool_frac = clampd(s->coolant_flow_frac, 0.0, 1.3);
    double foul = clampd(s->fouling_factor, 0.0, 0.85);
    double quench = clampd(s->quench_flag, 0.0, 1.0);
    double t_amb = clampd(s->ambient_temp_k, 250.0, 340.0);

    const double T_ref = 515.15;  /* 242.0 C nominal Ag catalyst bed */
    const double T_bfw = 489.0;   /* 215.9 C boiling feedwater inlet */
    const double C_r = 45.0;      /* MJ/K multi-tubular reactor & catalyst bed */
    const double C_j = 30.0;      /* MJ/K boiling-water shell jacket */

    double q_exo_mw = 0.0;
    double sel_pct = 84.0;
    double eo_th = 0.0;

    if (online > 0.5) {
        double arg1 = clampd(8200.0 * (1.0 / T_ref - 1.0 / t_r), -12.0, 4.5);
        double arg2 = clampd(10800.0 * (1.0 / T_ref - 1.0 / t_r), -14.0, 5.5);
        double k1 = exp(arg1);
        double k2 = exp(arg2);

        double inhib = 1.0 - 0.88 * quench;
        double r1_raw = pow(fmax(0.05, feed_ratio), 0.65) * pow(o2_ratio, 0.75) * k1 * inhib;
        double r2_raw = 0.19 * pow(fmax(0.05, feed_ratio), 0.50) * pow(o2_ratio, 1.40) * k2 * inhib;

        /* Stoichiometric O2 exhaustion saturation prevents non-physical blowup */
        double sat = 1.0 / (1.0 + 0.14 * (r1_raw + 2.4 * r2_raw));
        /* Normalize so at nominal (r1=1.0, r2=0.19), sat_nom = 1/(1+0.14*1.456) = 0.8307 */
        double norm = 1.0 / 0.8307;
        double r1 = r1_raw * sat * norm;
        double r2 = r2_raw * sat * norm;

        double r_tot = r1 + r2;
        if (r_tot > 1e-6) {
            sel_pct = clampd((r1 / r_tot) * 100.0, 35.0, 92.0);
        }
        q_exo_mw = 16.2 * r1 + 43.5 * r2;  /* 24.47 MW at nominal */
        eo_th = 42.5 * r1;
    }

    /* Jacket heat transfer & boiling steam drum removal (MW) */
    double ua_eff = 1.631 * (1.0 - 0.45 * foul) * (0.10 + 0.90 * cool_frac);
    double q_cool_mw = ua_eff * (t_r - t_j);
    double q_quench_mw = quench * 2.4 * fmax(0.0, t_r - 360.0) * 0.08;
    double q_loss_r = 0.0022 * (t_r - t_amb);

    double q_steam_mw = 2.20 * cool_frac * fmax(0.0, t_j - T_bfw) + 0.0020 * (t_j - t_amb);

    /* ODE derivatives (K/s, K/s, bar/s) */
    dy[0] = (q_exo_mw - q_cool_mw - q_quench_mw - q_loss_r) / C_r;
    dy[1] = (q_cool_mw - q_steam_mw) / C_j;

    /* Reactor pressure rises sharply during thermal runaway due to CO2/H2O molar expansion */
    double p_target = online > 0.5
        ? clampd(18.8 + 0.145 * fmax(0.0, t_r - 515.15) + 0.8 * (o2_ratio - 1.0) - 2.2 * quench, 12.0, 30.0)
        : 2.5;
    dy[2] = (p_target - p_r) / 45.0;

    if (out_sel_pct) *out_sel_pct = sel_pct;
    if (out_exo_mw) *out_exo_mw = q_exo_mw;
    if (out_eo_th) *out_eo_th = eo_th;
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
    EOReactorState* s = (EOReactorState*)calloc(1, sizeof(EOReactorState));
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
    init_defaults((EOReactorState*)c);
    return fmi2OK;
}

fmi2Status fmi2SetReal(fmi2Component c, const fmi2ValueReference vr[], size_t nvr, const fmi2Real value[]) {
    if (!c) return fmi2Error;
    EOReactorState* s = (EOReactorState*)c;
    for (size_t i = 0; i < nvr; ++i) {
        switch (vr[i]) {
            case 0: s->ethylene_feed_kg_s = value[i]; break;
            case 1: s->o2_mol_pct = value[i]; break;
            case 2: s->coolant_flow_frac = value[i]; break;
            case 3: s->fouling_factor = value[i]; break;
            case 4: s->quench_flag = value[i]; break;
            case 5: s->ambient_temp_k = value[i]; break;
            case 6: s->online_flag = value[i]; break;
            default: break;
        }
    }
    return fmi2OK;
}

fmi2Status fmi2GetReal(fmi2Component c, const fmi2ValueReference vr[], size_t nvr, fmi2Real value[]) {
    if (!c) return fmi2Error;
    EOReactorState* s = (EOReactorState*)c;
    for (size_t i = 0; i < nvr; ++i) {
        switch (vr[i]) {
            case 0: value[i] = s->ethylene_feed_kg_s; break;
            case 1: value[i] = s->o2_mol_pct; break;
            case 2: value[i] = s->coolant_flow_frac; break;
            case 3: value[i] = s->fouling_factor; break;
            case 4: value[i] = s->quench_flag; break;
            case 5: value[i] = s->ambient_temp_k; break;
            case 6: value[i] = s->online_flag; break;
            case 10: value[i] = s->reactor_temp_k; break;
            case 11: value[i] = s->jacket_temp_k; break;
            case 12: value[i] = s->reactor_press_bar; break;
            case 13: value[i] = s->selectivity_pct; break;
            case 14: value[i] = s->exo_duty_mw; break;
            case 15: value[i] = s->eo_prod_t_h; break;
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
    EOReactorState* s = (EOReactorState*)c;

    double y[3] = { s->reactor_temp_k, s->jacket_temp_k, s->reactor_press_bar };
    double sel = s->selectivity_pct;
    double exo = s->exo_duty_mw;
    double eo_th = s->eo_prod_t_h;

    if (communicationStepSize <= 0.0) {
        double tmp[3];
        derivs(s, y, tmp, &sel, &exo, &eo_th);
        s->selectivity_pct = sel;
        s->exo_duty_mw = exo;
        s->eo_prod_t_h = eo_th;
        return fmi2OK;
    }

    int n_sub = (int)ceil(communicationStepSize / 1.5);
    if (n_sub < 1) n_sub = 1;
    if (n_sub > 2500) n_sub = 2500;
    double h = communicationStepSize / (double)n_sub;

    for (int step = 0; step < n_sub; ++step) {
        double k1[3], k2[3], k3[3], k4[3], yt[3];
        derivs(s, y, k1, &sel, &exo, &eo_th);
        for (int j = 0; j < 3; ++j) yt[j] = y[j] + 0.5 * h * k1[j];
        derivs(s, yt, k2, NULL, NULL, NULL);
        for (int j = 0; j < 3; ++j) yt[j] = y[j] + 0.5 * h * k2[j];
        derivs(s, yt, k3, NULL, NULL, NULL);
        for (int j = 0; j < 3; ++j) yt[j] = y[j] + h * k3[j];
        derivs(s, yt, k4, NULL, NULL, NULL);
        for (int j = 0; j < 3; ++j) {
            y[j] += (h / 6.0) * (k1[j] + 2.0 * k2[j] + 2.0 * k3[j] + k4[j]);
        }
        y[0] = clampd(y[0], 280.0, 653.15);  /* max 380 C safety ceiling */
        y[1] = clampd(y[1], 280.0, 610.0);
        y[2] = clampd(y[2], 1.0, 30.0);
    }

    /* Final algebraic outputs at updated state */
    double tmp[3];
    derivs(s, y, tmp, &sel, &exo, &eo_th);

    s->reactor_temp_k = y[0];
    s->jacket_temp_k = y[1];
    s->reactor_press_bar = y[2];
    s->selectivity_pct = sel;
    s->exo_duty_mw = exo;
    s->eo_prod_t_h = eo_th;
    return fmi2OK;
}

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
