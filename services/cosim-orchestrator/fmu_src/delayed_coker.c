/*
 * Gulf Coast Cyber — Native FMI 2.0 Co-Simulation FMU: Delayed Coker Drum & Foamover Hydraulics
 *
 * 3-State RK4 SI Co-Simulation FMU for ExxonMobil Baton Rouge (`COKER-2`) & Motiva (`DCU-2`):
 *   1. Coke Drum Solid Bed Level (`drum_coke_level_pct`, 18h coking cycle)
 *   2. Vapor-Liquid Foam Level (`foam_height_pct`, neutron radar alarm >= 88%)
 *   3. Overhead Vapor Temp (`overhead_vapor_c`, nominal ~438 C)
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
    double resid_feed_kbpd;
    double furnace_cot_c;
    double antifoam_pct;
    double drum_press_bar;
    double foamover_fault_flag;
    double ambient_temp_k;
    double online_flag;

    /* States / Outputs (VR 10..15) */
    double drum_coke_level_pct;
    double foam_height_pct;
    double overhead_vapor_c;
    double gasoil_yield_pct;
    double coke_yield_pct;
    double blowdown_relief_mscfh;
} CokerState;

static double clampd(double v, double lo, double hi) {
    if (v < lo) return lo;
    if (v > hi) return hi;
    return v;
}

static void init_defaults(CokerState* s) {
    s->resid_feed_kbpd = 127.6;
    s->furnace_cot_c = 496.0;
    s->antifoam_pct = 85.0;
    s->drum_press_bar = 2.4;
    s->foamover_fault_flag = 0.0;
    s->ambient_temp_k = 299.0;
    s->online_flag = 1.0;

    s->drum_coke_level_pct = 52.0;
    s->foam_height_pct = 58.0;
    s->overhead_vapor_c = 438.0;
    s->gasoil_yield_pct = 62.0;
    s->coke_yield_pct = 26.5;
    s->blowdown_relief_mscfh = 0.0;
}

static void derivs(
    const CokerState* s,
    const double y[3],
    double dy[3],
    double* out_lcgo,
    double* out_coke,
    double* out_rel
) {
    double bed = clampd(y[0], 5.0, 96.0);
    double foam = clampd(y[1], 10.0, 100.0);
    double ovhd = clampd(y[2], 25.0, 540.0);

    double online = (s->online_flag >= 0.5 && s->resid_feed_kbpd > 5.0) ? 1.0 : 0.0;
    double cot = clampd(s->furnace_cot_c, 450.0, 530.0);
    double af = clampd(s->antifoam_pct, 0.0, 100.0);
    double p_bar = clampd(s->drum_press_bar, 1.0, 6.0);
    double fault = s->foamover_fault_flag >= 0.5 ? 1.0 : 0.0;
    double t_amb_c = clampd(s->ambient_temp_k - 273.15, -5.0, 55.0);

    double bed_tgt = 52.0;
    double foam_tgt = 20.0;
    double ovhd_tgt = t_amb_c;
    double lcgo = 0.0, coke = 0.0, rel = 0.0;

    if (online > 0.5) {
        /* 18-hr coking bed rises gradually; clamped around nominal operating mid-cycle */
        bed_tgt = clampd(52.0 + (s->resid_feed_kbpd / 127.6 - 1.0) * 14.0, 35.0, 78.0);
        /* Antifoam starvation + high COT drive exponential hydrocarbon foam expansion */
        double af_def = fmax(0.0, 80.0 - af) * 0.45;
        double cot_pen = fmax(0.0, cot - 500.0) * 0.95;
        foam_tgt = clampd(bed + 6.0 + af_def + cot_pen + fault * 34.0, 30.0, 99.5);
        ovhd_tgt = cot - 58.0 + (p_bar - 2.4) * 4.5;

        coke = clampd(26.5 + (p_bar - 2.4) * 2.2 - (cot - 496.0) * 0.15, 20.0, 34.0);
        lcgo = clampd(62.0 - (coke - 26.5) * 0.85, 50.0, 68.0);
        if (foam >= 88.0) {
            rel = clampd((foam - 84.0) * 7.5 + fault * 42.0, 0.0, 160.0);
        }
    }

    dy[0] = (bed_tgt - bed) / 600.0;
    dy[1] = (foam_tgt - foam) / 38.0;
    dy[2] = (ovhd_tgt - ovhd) / 65.0;

    if (out_lcgo) *out_lcgo = lcgo;
    if (out_coke) *out_coke = coke;
    if (out_rel) *out_rel = rel;
}

/* ==================== FMI 2.0 C ABI EXPORTS ==================== */
fmi2String fmi2GetTypesPlatform(void) { return "default"; }
fmi2String fmi2GetVersion(void) { return "2.0"; }
fmi2Component fmi2Instantiate(fmi2String n, fmi2Type t, fmi2String g, fmi2String r, const fmi2CallbackFunctions* f, fmi2Boolean v, fmi2Boolean l) {
    (void)n;(void)t;(void)g;(void)r;(void)f;(void)v;(void)l;
    CokerState* s = (CokerState*)calloc(1, sizeof(CokerState));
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
fmi2Status fmi2Reset(fmi2Component c) { if (!c) return fmi2Error; init_defaults((CokerState*)c); return fmi2OK; }

fmi2Status fmi2SetReal(fmi2Component c, const fmi2ValueReference vr[], size_t nvr, const fmi2Real value[]) {
    if (!c) return fmi2Error;
    CokerState* s = (CokerState*)c;
    for (size_t i = 0; i < nvr; ++i) {
        switch (vr[i]) {
            case 0: s->resid_feed_kbpd = value[i]; break;
            case 1: s->furnace_cot_c = value[i]; break;
            case 2: s->antifoam_pct = value[i]; break;
            case 3: s->drum_press_bar = value[i]; break;
            case 4: s->foamover_fault_flag = value[i]; break;
            case 5: s->ambient_temp_k = value[i]; break;
            case 6: s->online_flag = value[i]; break;
            default: break;
        }
    }
    return fmi2OK;
}

fmi2Status fmi2GetReal(fmi2Component c, const fmi2ValueReference vr[], size_t nvr, fmi2Real value[]) {
    if (!c) return fmi2Error;
    CokerState* s = (CokerState*)c;
    for (size_t i = 0; i < nvr; ++i) {
        switch (vr[i]) {
            case 0: value[i] = s->resid_feed_kbpd; break;
            case 1: value[i] = s->furnace_cot_c; break;
            case 2: value[i] = s->antifoam_pct; break;
            case 3: value[i] = s->drum_press_bar; break;
            case 4: value[i] = s->foamover_fault_flag; break;
            case 5: value[i] = s->ambient_temp_k; break;
            case 6: value[i] = s->online_flag; break;
            case 10: value[i] = s->drum_coke_level_pct; break;
            case 11: value[i] = s->foam_height_pct; break;
            case 12: value[i] = s->overhead_vapor_c; break;
            case 13: value[i] = s->gasoil_yield_pct; break;
            case 14: value[i] = s->coke_yield_pct; break;
            case 15: value[i] = s->blowdown_relief_mscfh; break;
            default: value[i] = 0.0; break;
        }
    }
    return fmi2OK;
}

fmi2Status fmi2DoStep(fmi2Component c, fmi2Real t0, fmi2Real dt, fmi2Boolean noSet) {
    (void)t0;(void)noSet;
    if (!c) return fmi2Error;
    CokerState* s = (CokerState*)c;
    double y[3] = { s->drum_coke_level_pct, s->foam_height_pct, s->overhead_vapor_c };
    double lcgo = s->gasoil_yield_pct, ck = s->coke_yield_pct, rel = s->blowdown_relief_mscfh;
    if (dt <= 0.0) {
        double tmp[3];
        derivs(s, y, tmp, &lcgo, &ck, &rel);
        s->gasoil_yield_pct = lcgo; s->coke_yield_pct = ck; s->blowdown_relief_mscfh = rel;
        return fmi2OK;
    }
    int n_sub = (int)ceil(dt / 2.0);
    if (n_sub < 1) n_sub = 1;
    if (n_sub > 2000) n_sub = 2000;
    double h = dt / (double)n_sub;
    for (int step = 0; step < n_sub; ++step) {
        double k1[3], k2[3], k3[3], k4[3], yt[3];
        derivs(s, y, k1, NULL, NULL, NULL);
        for (int j = 0; j < 3; ++j) yt[j] = y[j] + 0.5 * h * k1[j];
        derivs(s, yt, k2, NULL, NULL, NULL);
        for (int j = 0; j < 3; ++j) yt[j] = y[j] + 0.5 * h * k2[j];
        derivs(s, yt, k3, NULL, NULL, NULL);
        for (int j = 0; j < 3; ++j) yt[j] = y[j] + h * k3[j];
        derivs(s, yt, k4, NULL, NULL, NULL);
        for (int j = 0; j < 3; ++j) y[j] += (h / 6.0) * (k1[j] + 2.0 * k2[j] + 2.0 * k3[j] + k4[j]);
    }
    double tmp[3];
    derivs(s, y, tmp, &lcgo, &ck, &rel);
    s->drum_coke_level_pct = y[0]; s->foam_height_pct = y[1]; s->overhead_vapor_c = y[2];
    s->gasoil_yield_pct = lcgo; s->coke_yield_pct = ck; s->blowdown_relief_mscfh = rel;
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
