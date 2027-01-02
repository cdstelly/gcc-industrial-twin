/*
 * Gulf Coast Cyber — Native FMI 2.0 Co-Simulation FMU: SHOP Alpha Olefins Oligomerization Reactor
 *
 * 3-State RK4 SI Co-Simulation FMU for Shell Geismar (`SHOP-AO4`, 425 kt/yr Expansion):
 *   1. Ni-Catalyst Loop Reactor Temp (`rx_temp_c`, nominal 96 C; exotherm alarm >= 135 C)
 *   2. High-Pressure Oligomerization Pressure (`rx_press_bar`, nominal 108 bar; PSV-401 @ 128 bar)
 *   3. Schulz-Flory Chain-Growth Factor K (`schulz_flory_k`, nominal 0.76 -> C4-C20 LAO distribution)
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
    double cw_flow_pct;
    double recycle_comp_pct;
    double hx_fouling_rf;
    double exotherm_fault_flag;
    double cw_supply_c;
    double online_flag;

    /* States / Outputs (VR 10..15) */
    double rx_temp_c;
    double rx_press_bar;
    double schulz_flory_k;
    double c10_c14_selectivity_pct;
    double lao_prod_th;
    double relief_mscfh;
} SHOPState;

static double clampd(double v, double lo, double hi) {
    if (v < lo) return lo;
    if (v > hi) return hi;
    return v;
}

static void init_defaults(SHOPState* s) {
    s->ethylene_feed_th = 52.0;
    s->cw_flow_pct = 92.0;
    s->recycle_comp_pct = 88.0;
    s->hx_fouling_rf = 0.0003;
    s->exotherm_fault_flag = 0.0;
    s->cw_supply_c = 28.5;
    s->online_flag = 1.0;

    s->rx_temp_c = 96.0;
    s->rx_press_bar = 108.0;
    s->schulz_flory_k = 0.760;
    s->c10_c14_selectivity_pct = 38.4;
    s->lao_prod_th = 48.9;
    s->relief_mscfh = 0.0;
}

static void derivs(
    const SHOPState* s,
    const double y[3],
    double dy[3],
    double* out_sel,
    double* out_lao,
    double* out_rel
) {
    double t_rx = clampd(y[0], 20.0, 220.0);
    double p_rx = clampd(y[1], 10.0, 165.0);
    double k_sf = clampd(y[2], 0.50, 0.90);

    double online = (s->online_flag >= 0.5 && s->ethylene_feed_th > 2.0) ? 1.0 : 0.0;
    double feed = clampd(s->ethylene_feed_th, 0.0, 80.0);
    double cw = clampd(s->cw_flow_pct, 15.0, 110.0);
    double rec = clampd(s->recycle_comp_pct, 25.0, 110.0);
    double foul = clampd(s->hx_fouling_rf, 0.0, 0.005);
    double cw_c = clampd(s->cw_supply_c, 15.0, 42.0);
    double fault = s->exotherm_fault_flag >= 0.5 ? 1.0 : 0.0;

    double t_tgt = cw_c;
    double p_tgt = 42.0;
    double k_tgt = 0.760;
    double sel_pct = 0.0;
    double lao_th = 0.0;
    double relief = 0.0;

    if (online > 0.5) {
        double ntu = fmax(0.25, 2.4 * (cw / 100.0) / (1.0 + foul * 1400.0));
        double eps = ntu / (1.0 + ntu);
        /* Exothermic Ni-catalyst oligomerization heat accelerates exponentially above 115 C */
        double arrh = exp(clampd((t_rx - 96.0) / 85.0, -0.5, 0.95)) - 1.0;
        t_tgt = 82.0 + (cw_c - 28.5) * 0.45 + (1.0 - eps) * 48.0 + fault * 48.0 + arrh * 18.0 + fmax(0.0, 90.0 - rec) * 0.35;
        p_tgt = 108.0 + (t_rx - 96.0) * 0.52 + fault * 8.0;
        /* Higher temperature shifts Schulz-Flory K lower (more C4/C6, less detergent-range C10-C14) */
        k_tgt = clampd(0.760 - (t_rx - 96.0) * 0.0018, 0.58, 0.84);

        /* Detergent-range C10-C14 fraction from Schulz-Flory geometric mass distribution */
        sel_pct = clampd(38.4 * exp(-pow((k_sf - 0.76) / 0.14, 2.0)), 18.0, 42.0);
        lao_th = feed * clampd(0.94 - fmax(0.0, t_rx - 125.0) * 0.004, 0.65, 0.96);
        if (p_rx >= 128.0) {
            relief = clampd((p_rx - 125.0) * 9.5, 0.0, 190.0);
        }
    }

    dy[0] = (t_tgt - t_rx) / 45.0;
    dy[1] = (p_tgt - p_rx) / 30.0;
    dy[2] = (k_tgt - k_sf) / 60.0;

    if (out_sel) *out_sel = sel_pct;
    if (out_lao) *out_lao = lao_th;
    if (out_rel) *out_rel = relief;
}

/* ==================== FMI 2.0 C ABI EXPORTS ==================== */
fmi2String fmi2GetTypesPlatform(void) { return "default"; }
fmi2String fmi2GetVersion(void) { return "2.0"; }
fmi2Component fmi2Instantiate(fmi2String n, fmi2Type t, fmi2String g, fmi2String r, const fmi2CallbackFunctions* f, fmi2Boolean v, fmi2Boolean l) {
    (void)n;(void)t;(void)g;(void)r;(void)f;(void)v;(void)l;
    SHOPState* s = (SHOPState*)calloc(1, sizeof(SHOPState));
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
fmi2Status fmi2Reset(fmi2Component c) { if (!c) return fmi2Error; init_defaults((SHOPState*)c); return fmi2OK; }

fmi2Status fmi2SetReal(fmi2Component c, const fmi2ValueReference vr[], size_t nvr, const fmi2Real value[]) {
    if (!c) return fmi2Error;
    SHOPState* s = (SHOPState*)c;
    for (size_t i = 0; i < nvr; ++i) {
        switch (vr[i]) {
            case 0: s->ethylene_feed_th = value[i]; break;
            case 1: s->cw_flow_pct = value[i]; break;
            case 2: s->recycle_comp_pct = value[i]; break;
            case 3: s->hx_fouling_rf = value[i]; break;
            case 4: s->exotherm_fault_flag = value[i]; break;
            case 5: s->cw_supply_c = value[i]; break;
            case 6: s->online_flag = value[i]; break;
            default: break;
        }
    }
    return fmi2OK;
}

fmi2Status fmi2GetReal(fmi2Component c, const fmi2ValueReference vr[], size_t nvr, fmi2Real value[]) {
    if (!c) return fmi2Error;
    SHOPState* s = (SHOPState*)c;
    for (size_t i = 0; i < nvr; ++i) {
        switch (vr[i]) {
            case 0: value[i] = s->ethylene_feed_th; break;
            case 1: value[i] = s->cw_flow_pct; break;
            case 2: value[i] = s->recycle_comp_pct; break;
            case 3: value[i] = s->hx_fouling_rf; break;
            case 4: value[i] = s->exotherm_fault_flag; break;
            case 5: value[i] = s->cw_supply_c; break;
            case 6: value[i] = s->online_flag; break;
            case 10: value[i] = s->rx_temp_c; break;
            case 11: value[i] = s->rx_press_bar; break;
            case 12: value[i] = s->schulz_flory_k; break;
            case 13: value[i] = s->c10_c14_selectivity_pct; break;
            case 14: value[i] = s->lao_prod_th; break;
            case 15: value[i] = s->relief_mscfh; break;
            default: value[i] = 0.0; break;
        }
    }
    return fmi2OK;
}

fmi2Status fmi2DoStep(fmi2Component c, fmi2Real t0, fmi2Real dt, fmi2Boolean noSet) {
    (void)t0;(void)noSet;
    if (!c) return fmi2Error;
    SHOPState* s = (SHOPState*)c;
    double y[3] = { s->rx_temp_c, s->rx_press_bar, s->schulz_flory_k };
    double sel = s->c10_c14_selectivity_pct, lao = s->lao_prod_th, rel = s->relief_mscfh;
    if (dt <= 0.0) {
        double tmp[3];
        derivs(s, y, tmp, &sel, &lao, &rel);
        s->c10_c14_selectivity_pct = sel; s->lao_prod_th = lao; s->relief_mscfh = rel;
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
    derivs(s, y, tmp, &sel, &lao, &rel);
    s->rx_temp_c = y[0]; s->rx_press_bar = y[1]; s->schulz_flory_k = y[2];
    s->c10_c14_selectivity_pct = sel; s->lao_prod_th = lao; s->relief_mscfh = rel;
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
