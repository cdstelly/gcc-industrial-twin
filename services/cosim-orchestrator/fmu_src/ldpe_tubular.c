/*
 * Gulf Coast Cyber — Native FMI 2.0 Co-Simulation FMU: High-Pressure LDPE Tubular Reactor
 *
 * 3-State RK4 SI Co-Simulation FMU for Lake Charles (`LDPE-1`, 2,600-bar hyper-compressor + peroxide initiator):
 *   1. Peak Polymerization Temp (`peak_temp_c`, nominal 282 C; ethylene decomp runaway >= 330 C)
 *   2. Hyper-Pressure Reactor Pressure (`reactor_press_bar`, nominal 2,600 bar; RD-601 burst >= 3,100 bar)
 *   3. Per-Pass Ethylene Conversion (`conversion_pct`, ~31.5%)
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
    double ethylene_feed_th;
    double hyper_press_sp_bar;
    double peroxide_dose_pct;
    double jacket_cool_pct;
    double decomp_fault_flag;
    double ambient_temp_k;
    double online_flag;

    /* States / Outputs (VR 10..15) */
    double peak_temp_c;
    double reactor_press_bar;
    double conversion_pct;
    double ldpe_prod_th;
    double rd601_burst_flag;
    double decomp_relief_mscfh;
} LDPEState;

static double clampd(double v, double lo, double hi) {
    if (v < lo) return lo;
    if (v > hi) return hi;
    return v;
}

static void init_defaults(LDPEState* s) {
    s->ethylene_feed_th = 52.0;
    s->hyper_press_sp_bar = 2600.0;
    s->peroxide_dose_pct = 55.0;
    s->jacket_cool_pct = 92.0;
    s->decomp_fault_flag = 0.0;
    s->ambient_temp_k = 297.0;
    s->online_flag = 1.0;

    s->peak_temp_c = 282.0;
    s->reactor_press_bar = 2600.0;
    s->conversion_pct = 31.5;
    s->ldpe_prod_th = 50.4;
    s->rd601_burst_flag = 0.0;
    s->decomp_relief_mscfh = 0.0;
}

static void derivs(
    const LDPEState* s,
    const double y[3],
    double dy[3],
    double* out_prod,
    double* out_burst,
    double* out_rel
) {
    double t_pk = clampd(y[0], 25.0, 580.0);
    double p_bar = clampd(y[1], 100.0, 4200.0);
    double conv = clampd(y[2], 0.0, 48.0);

    double online = (s->online_flag >= 0.5 && s->ethylene_feed_th > 2.0) ? 1.0 : 0.0;
    double feed = clampd(s->ethylene_feed_th, 0.0, 80.0);
    double p_sp = clampd(s->hyper_press_sp_bar, 1500.0, 3200.0);
    double perox = clampd(s->peroxide_dose_pct, 10.0, 120.0);
    double cool = clampd(s->jacket_cool_pct, 15.0, 110.0);
    double fault = s->decomp_fault_flag >= 0.5 ? 1.0 : 0.0;
    double t_amb_c = clampd(s->ambient_temp_k - 273.15, -5.0, 50.0);

    double t_tgt = t_amb_c;
    double p_tgt = 250.0;
    double c_tgt = 0.0;
    double prod = 0.0, burst = 0.0, rel = 0.0;

    if (online > 0.5) {
        /* Arrhenius free-radical polymerization + ethylene decomposition runaway >330 C */
        double arrh = exp(clampd((t_pk - 282.0) / 70.0, -0.5, 1.4)) - 1.0;
        double perox_dt = (perox - 55.0) * 1.15;
        double cool_def = fmax(0.0, 92.0 - cool) * 0.95;
        t_tgt = 282.0 + perox_dt + cool_def + fault * 68.0 + arrh * 32.0;
        p_tgt = p_sp + fmax(0.0, t_pk - 310.0) * 12.5 + fault * 420.0;
        c_tgt = clampd(31.5 + (p_sp - 2600.0) * 0.008 + (perox - 55.0) * 0.12 - fmax(0.0, t_pk - 325.0) * 0.35, 12.0, 42.0);

        prod = feed * clampd(c_tgt / 31.5, 0.2, 1.15) * 0.97;
        if (p_bar >= 3100.0 || t_pk >= 330.0) {
            burst = 1.0;
            rel = clampd(95.0 + fmax(0.0, p_bar - 3100.0) * 0.35 + fmax(0.0, t_pk - 330.0) * 1.8, 80.0, 320.0);
        }
    }

    dy[0] = (t_tgt - t_pk) / 28.0;
    dy[1] = (p_tgt - p_bar) / 22.0;
    dy[2] = (c_tgt - conv) / 40.0;

    if (out_prod) *out_prod = prod;
    if (out_burst) *out_burst = burst;
    if (out_rel) *out_rel = rel;
}

/* ==================== FMI 2.0 C ABI EXPORTS ==================== */
fmi2String fmi2GetTypesPlatform(void) { return "default"; }
fmi2String fmi2GetVersion(void) { return "2.0"; }
fmi2Component fmi2Instantiate(fmi2String n, fmi2Type t, fmi2String g, fmi2String r, const fmi2CallbackFunctions* f, fmi2Boolean v, fmi2Boolean l) {
    (void)n;(void)t;(void)g;(void)r;(void)f;(void)v;(void)l;
    LDPEState* s = (LDPEState*)calloc(1, sizeof(LDPEState));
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
fmi2Status fmi2Reset(fmi2Component c) { if (!c) return fmi2Error; init_defaults((LDPEState*)c); return fmi2OK; }

fmi2Status fmi2SetReal(fmi2Component c, const fmi2ValueReference vr[], size_t nvr, const fmi2Real value[]) {
    if (!c) return fmi2Error;
    LDPEState* s = (LDPEState*)c;
    for (size_t i = 0; i < nvr; ++i) {
        switch (vr[i]) {
            case 0: s->ethylene_feed_th = value[i]; break;
            case 1: s->hyper_press_sp_bar = value[i]; break;
            case 2: s->peroxide_dose_pct = value[i]; break;
            case 3: s->jacket_cool_pct = value[i]; break;
            case 4: s->decomp_fault_flag = value[i]; break;
            case 5: s->ambient_temp_k = value[i]; break;
            case 6: s->online_flag = value[i]; break;
            default: break;
        }
    }
    return fmi2OK;
}

fmi2Status fmi2GetReal(fmi2Component c, const fmi2ValueReference vr[], size_t nvr, fmi2Real value[]) {
    if (!c) return fmi2Error;
    LDPEState* s = (LDPEState*)c;
    for (size_t i = 0; i < nvr; ++i) {
        switch (vr[i]) {
            case 0: value[i] = s->ethylene_feed_th; break;
            case 1: value[i] = s->hyper_press_sp_bar; break;
            case 2: value[i] = s->peroxide_dose_pct; break;
            case 3: value[i] = s->jacket_cool_pct; break;
            case 4: value[i] = s->decomp_fault_flag; break;
            case 5: value[i] = s->ambient_temp_k; break;
            case 6: value[i] = s->online_flag; break;
            case 10: value[i] = s->peak_temp_c; break;
            case 11: value[i] = s->reactor_press_bar; break;
            case 12: value[i] = s->conversion_pct; break;
            case 13: value[i] = s->ldpe_prod_th; break;
            case 14: value[i] = s->rd601_burst_flag; break;
            case 15: value[i] = s->decomp_relief_mscfh; break;
            default: value[i] = 0.0; break;
        }
    }
    return fmi2OK;
}

fmi2Status fmi2DoStep(fmi2Component c, fmi2Real t0, fmi2Real dt, fmi2Boolean noSet) {
    (void)t0;(void)noSet;
    if (!c) return fmi2Error;
    LDPEState* s = (LDPEState*)c;
    double y[3] = { s->peak_temp_c, s->reactor_press_bar, s->conversion_pct };
    double prod = s->ldpe_prod_th, burst = s->rd601_burst_flag, rel = s->decomp_relief_mscfh;
    if (dt <= 0.0) {
        double tmp[3];
        derivs(s, y, tmp, &prod, &burst, &rel);
        s->ldpe_prod_th = prod; s->rd601_burst_flag = burst; s->decomp_relief_mscfh = rel;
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
    derivs(s, y, tmp, &prod, &burst, &rel);
    s->peak_temp_c = y[0]; s->reactor_press_bar = y[1]; s->conversion_pct = y[2];
    s->ldpe_prod_th = prod; s->rd601_burst_flag = burst; s->decomp_relief_mscfh = rel;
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
