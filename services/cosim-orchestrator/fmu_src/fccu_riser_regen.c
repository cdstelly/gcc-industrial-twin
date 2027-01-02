/*
 * Gulf Coast Cyber — Native FMI 2.0 Co-Simulation FMU: FCCU Riser & Catalyst Regenerator
 *
 * 4-State RK4 SI Co-Simulation FMU shared by Motiva Port Arthur (`FCCU-3`) and
 * ExxonMobil Baton Rouge (`PCLA-3`, 136k BPD Mega-FCCU):
 *   1. Riser Reactor Outlet Temp (`riser_temp_c`, ~534 C)
 *   2. Regenerator Dense Bed Temp (`regen_bed_temp_c`, ~704 C)
 *   3. Cyclone Dilute-Phase Temp (`cyclone_temp_c`, CO afterburn runaway >= 755 C)
 *   4. Coke on Regenerated Catalyst (`coke_on_cat_wt_pct`, ~0.18 wt%)
 */

#include <math.h>
#include <stdlib.h>

typedef void* fmi2Component;
typedef void* fmi2ComponentEnvironment;
typedef unsigned int fmi2ValueReference;
typedef double fmi2Real;
typedef int fmi2Integer;
typedef int fmi2Boolean;
typedef const char* fmi2String;

typedef enum { fmi2OK = 0, fmi2Warning = 1, fmi2Discard = 2, fmi2Error = 3, fmi2Fatal = 4, fmi2Pending = 5 } fmi2Status;
typedef enum { fmi2ModelExchange = 0, fmi2CoSimulation = 1 } fmi2Type;

typedef struct {
    void (*logger)(fmi2ComponentEnvironment, fmi2String, fmi2Status, fmi2String, fmi2String, ...);
    void* (*allocateMemory)(size_t, size_t);
    void (*freeMemory)(void*);
    void (*stepFinished)(fmi2ComponentEnvironment, fmi2Status);
    fmi2ComponentEnvironment componentEnvironment;
} fmi2CallbackFunctions;

typedef struct {
    /* Inputs (VR 0..6) */
    double vgo_feed_kbpd;
    double air_blower_pct;
    double slide_valve_pct;
    double feed_preheat_c;
    double afterburn_fault_flag;
    double ambient_temp_k;
    double online_flag;

    /* States / Outputs (VR 10..15) */
    double riser_temp_c;
    double regen_bed_temp_c;
    double cyclone_temp_c;
    double coke_on_cat_wt_pct;
    double gasoline_yield_pct;
    double flue_relief_mscfh;
} FCCUState;

static double clampd(double v, double lo, double hi) {
    if (v < lo) return lo;
    if (v > hi) return hi;
    return v;
}

static void init_defaults(FCCUState* s) {
    s->vgo_feed_kbpd = 136.0;
    s->air_blower_pct = 84.0;
    s->slide_valve_pct = 64.0;
    s->feed_preheat_c = 345.0;
    s->afterburn_fault_flag = 0.0;
    s->ambient_temp_k = 299.0;
    s->online_flag = 1.0;

    s->riser_temp_c = 534.0;
    s->regen_bed_temp_c = 704.0;
    s->cyclone_temp_c = 711.0;
    s->coke_on_cat_wt_pct = 0.18;
    s->gasoline_yield_pct = 54.2;
    s->flue_relief_mscfh = 0.0;
}

static void derivs(
    const FCCUState* s,
    const double y[4],
    double dy[4],
    double* out_gaso_pct,
    double* out_relief
) {
    double t_ris = clampd(y[0], 30.0, 620.0);
    double t_reg = clampd(y[1], 30.0, 860.0);
    double t_cyc = clampd(y[2], 30.0, 920.0);
    double c_reg = clampd(y[3], 0.02, 1.50);

    double online = (s->online_flag >= 0.5 && s->vgo_feed_kbpd > 5.0) ? 1.0 : 0.0;
    double air = clampd(s->air_blower_pct, 25.0, 115.0);
    double slv = clampd(s->slide_valve_pct, 10.0, 100.0);
    double pre = clampd(s->feed_preheat_c, 220.0, 400.0);
    double t_amb_c = clampd(s->ambient_temp_k - 273.15, -10.0, 60.0);
    double fault = s->afterburn_fault_flag >= 0.5 ? 1.0 : 0.0;

    double ris_tgt = t_amb_c;
    double reg_tgt = t_amb_c;
    double cyc_tgt = t_amb_c;
    double coke_tgt = 0.18;
    double gaso = 0.0;
    double relief = 0.0;

    if (online > 0.5) {
        /* Hot regenerated catalyst circulation through slide valve drives riser temp */
        ris_tgt = 496.0 + (slv - 64.0) * 0.62 + (t_reg - 704.0) * 0.28 + (pre - 345.0) * 0.22 + 38.0;
        /* Coke combustion kinetics in dense bed (Arrhenius acceleration above 725 C) */
        double excess_air = fmax(0.0, air - 84.0);
        double arrh_boost = exp(clampd((t_reg - 704.0) / 140.0, -0.5, 0.8)) - 1.0;
        reg_tgt = 704.0 + excess_air * 1.55 + fault * 52.0 + arrh_boost * 18.0 - fmax(0.0, 84.0 - air) * 0.85;
        /* Dilute-phase CO afterburning in cyclone plenum when O2 breakthrough occurs */
        double co_afterburn_dt = 7.0 + fmax(0.0, air - 91.0) * 3.8 + fault * 42.0;
        cyc_tgt = t_reg + co_afterburn_dt;
        /* Coke on regenerated catalyst drops under excess air, rises under air starvation */
        coke_tgt = clampd(0.18 + fmax(0.0, 84.0 - air) * 0.014 - excess_air * 0.004, 0.04, 0.95);

        /* Gasoline cracking yield peaks around 535 C riser, degrades on overcracking or high coke */
        gaso = clampd(54.2 + 0.12 * (t_ris - 534.0) - 0.008 * pow(t_ris - 538.0, 2.0) - 9.0 * fmax(0.0, c_reg - 0.20), 34.0, 58.0);
        if (t_cyc >= 755.0 || t_reg >= 755.0) {
            double excess_t = fmax(t_cyc, t_reg) - 750.0;
            relief = clampd(excess_t * 2.4, 0.0, 180.0);
        }
    }

    dy[0] = (ris_tgt - t_ris) / 48.0;
    dy[1] = (reg_tgt - t_reg) / 75.0;
    dy[2] = (cyc_tgt - t_cyc) / 36.0;
    dy[3] = (coke_tgt - c_reg) / 90.0;

    if (out_gaso_pct) *out_gaso_pct = gaso;
    if (out_relief) *out_relief = relief;
}

/* ==================== FMI 2.0 C ABI EXPORTS ==================== */
fmi2String fmi2GetTypesPlatform(void) { return "default"; }
fmi2String fmi2GetVersion(void) { return "2.0"; }
fmi2Component fmi2Instantiate(fmi2String n, fmi2Type t, fmi2String g, fmi2String r, const fmi2CallbackFunctions* f, fmi2Boolean v, fmi2Boolean l) {
    (void)n;(void)t;(void)g;(void)r;(void)f;(void)v;(void)l;
    FCCUState* s = (FCCUState*)calloc(1, sizeof(FCCUState));
    if (!s) return NULL;
    init_defaults(s);
    return (fmi2Component)s;
}
void fmi2FreeInstance(fmi2Component c) { if (c) free(c); }
fmi2Status fmi2SetDebugLogging(fmi2Component c, fmi2Boolean l, size_t n, const fmi2String k[]) { (void)c;(void)l;(void)n;(void)k; return fmi2OK; }
fmi2Status fmi2SetupExperiment(fmi2Component c, fmi2Boolean td, fmi2Real tol, fmi2Real st, fmi2Boolean sd, fmi2Real sp) { (void)c;(void)td;(void)tol;(void)st;(void)sd;(void)sp; return fmi2OK; }
fmi2Status fmi2EnterInitializationMode(fmi2Component c) { (void)c; return fmi2OK; }
fmi2Status fmi2ExitInitializationMode(fmi2Component c) { (void)c; return fmi2OK; }
fmi2Status fmi2Terminate(fmi2Component c) { (void)c; return fmi2OK; }
fmi2Status fmi2Reset(fmi2Component c) { if (!c) return fmi2Error; init_defaults((FCCUState*)c); return fmi2OK; }

fmi2Status fmi2SetReal(fmi2Component c, const fmi2ValueReference vr[], size_t nvr, const fmi2Real value[]) {
    if (!c) return fmi2Error;
    FCCUState* s = (FCCUState*)c;
    for (size_t i = 0; i < nvr; ++i) {
        switch (vr[i]) {
            case 0: s->vgo_feed_kbpd = value[i]; break;
            case 1: s->air_blower_pct = value[i]; break;
            case 2: s->slide_valve_pct = value[i]; break;
            case 3: s->feed_preheat_c = value[i]; break;
            case 4: s->afterburn_fault_flag = value[i]; break;
            case 5: s->ambient_temp_k = value[i]; break;
            case 6: s->online_flag = value[i]; break;
            default: break;
        }
    }
    return fmi2OK;
}

fmi2Status fmi2GetReal(fmi2Component c, const fmi2ValueReference vr[], size_t nvr, fmi2Real value[]) {
    if (!c) return fmi2Error;
    FCCUState* s = (FCCUState*)c;
    for (size_t i = 0; i < nvr; ++i) {
        switch (vr[i]) {
            case 0: value[i] = s->vgo_feed_kbpd; break;
            case 1: value[i] = s->air_blower_pct; break;
            case 2: value[i] = s->slide_valve_pct; break;
            case 3: value[i] = s->feed_preheat_c; break;
            case 4: value[i] = s->afterburn_fault_flag; break;
            case 5: value[i] = s->ambient_temp_k; break;
            case 6: value[i] = s->online_flag; break;
            case 10: value[i] = s->riser_temp_c; break;
            case 11: value[i] = s->regen_bed_temp_c; break;
            case 12: value[i] = s->cyclone_temp_c; break;
            case 13: value[i] = s->coke_on_cat_wt_pct; break;
            case 14: value[i] = s->gasoline_yield_pct; break;
            case 15: value[i] = s->flue_relief_mscfh; break;
            default: value[i] = 0.0; break;
        }
    }
    return fmi2OK;
}

fmi2Status fmi2DoStep(fmi2Component c, fmi2Real t0, fmi2Real dt, fmi2Boolean noSet) {
    (void)t0;(void)noSet;
    if (!c) return fmi2Error;
    FCCUState* s = (FCCUState*)c;
    double y[4] = { s->riser_temp_c, s->regen_bed_temp_c, s->cyclone_temp_c, s->coke_on_cat_wt_pct };
    double gaso = s->gasoline_yield_pct, rel = s->flue_relief_mscfh;
    if (dt <= 0.0) {
        double tmp[4];
        derivs(s, y, tmp, &gaso, &rel);
        s->gasoline_yield_pct = gaso; s->flue_relief_mscfh = rel;
        return fmi2OK;
    }
    int n_sub = (int)ceil(dt / 2.0);
    if (n_sub < 1) n_sub = 1;
    if (n_sub > 2000) n_sub = 2000;
    double h = dt / (double)n_sub;
    for (int step = 0; step < n_sub; ++step) {
        double k1[4], k2[4], k3[4], k4[4], yt[4];
        derivs(s, y, k1, NULL, NULL);
        for (int j = 0; j < 4; ++j) yt[j] = y[j] + 0.5 * h * k1[j];
        derivs(s, yt, k2, NULL, NULL);
        for (int j = 0; j < 4; ++j) yt[j] = y[j] + 0.5 * h * k2[j];
        derivs(s, yt, k3, NULL, NULL);
        for (int j = 0; j < 4; ++j) yt[j] = y[j] + h * k3[j];
        derivs(s, yt, k4, NULL, NULL);
        for (int j = 0; j < 4; ++j) y[j] += (h / 6.0) * (k1[j] + 2.0 * k2[j] + 2.0 * k3[j] + k4[j]);
    }
    double tmp[4];
    derivs(s, y, tmp, &gaso, &rel);
    s->riser_temp_c = y[0]; s->regen_bed_temp_c = y[1]; s->cyclone_temp_c = y[2]; s->coke_on_cat_wt_pct = y[3];
    s->gasoline_yield_pct = gaso; s->flue_relief_mscfh = rel;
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
