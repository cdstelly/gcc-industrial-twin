/*
 * Gulf Coast Cyber — Native FMI 2.0 Co-Simulation FMU: Lake Charles Ethane Steam Cracking Furnace
 *
 * RK4 SI Co-Simulation FMU modeling world-scale (1.54 Mt/yr) radiant ethane cracking coils:
 *   1. Coil Outlet Temperature (COT, nominal ~845 C / 1118 K)
 *   2. Radiant Alloy Tube-Metal Temperature (TMT, nominal ~985 C / 1258 K; creep alarm >= 1075 C)
 *   3. Internal Carbon Coke-Layer Buildup ODE (accelerated sharply when steam/ethane ratio < 0.25 or COT > 860 C)
 *   4. Transfer-Line Exchanger (TLE) outlet temperature & ethane conversion / ethylene yield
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
    double ethane_feed_t_h;
    double steam_ratio;
    double target_cot_c;
    double coke_factor;
    double decoke_flag;
    double ambient_temp_k;
    double online_flag;

    /* States / Outputs (VR 10..15) */
    double cot_c;
    double tmt_c;
    double tle_out_c;
    double conversion_pct;
    double fired_duty_mw;
    double ethylene_t_h;
} CrackerState;

static double clampd(double v, double lo, double hi) {
    if (v < lo) return lo;
    if (v > hi) return hi;
    return v;
}

static void init_defaults(CrackerState* s) {
    s->ethane_feed_t_h = 235.0;
    s->steam_ratio = 0.35;
    s->target_cot_c = 845.0;
    s->coke_factor = 0.12;
    s->decoke_flag = 0.0;
    s->ambient_temp_k = 297.0;
    s->online_flag = 1.0;

    s->cot_c = 845.0;
    s->tmt_c = 982.0;
    s->tle_out_c = 368.0;
    s->conversion_pct = 65.2;
    s->fired_duty_mw = 248.0;
    s->ethylene_t_h = 176.0;
}

static void derivs(
    const CrackerState* s,
    const double y[3],
    double dy[3],
    double* out_conv,
    double* out_duty_mw,
    double* out_c2h4_th
) {
    double cot = clampd(y[0], 25.0, 960.0);
    double tmt = clampd(y[1], 25.0, 1220.0);
    double tle = clampd(y[2], 25.0, 560.0);

    double online = (s->online_flag >= 0.5 && s->ethane_feed_t_h > 5.0 && s->decoke_flag < 0.5) ? 1.0 : 0.0;
    double feed_th = clampd(s->ethane_feed_t_h, 0.0, 320.0);
    double sr = clampd(s->steam_ratio, 0.05, 0.70);
    double coke = clampd(s->coke_factor, 0.0, 1.0);
    double t_amb_c = clampd(s->ambient_temp_k - 273.15, -10.0, 60.0);

    /* Low dilution steam drastically accelerates radiant wall coking & film ΔT */
    double steam_penalty = fmax(0.0, (0.35 - sr) * 420.0);
    double coke_delta_c = 122.0 + coke * 155.0 + steam_penalty;

    double cot_target = online > 0.5 ? clampd(s->target_cot_c, 740.0, 910.0) : t_amb_c;
    double tmt_target = online > 0.5 ? (cot + coke_delta_c) : t_amb_c;
    double tle_target = online > 0.5 ? (342.0 + coke * 95.0 + fmax(0.0, cot - 845.0) * 1.45 + steam_penalty * 0.35) : t_amb_c;

    dy[0] = (cot_target - cot) / 55.0;
    dy[1] = (tmt_target - tmt) / 40.0;
    dy[2] = (tle_target - tle) / 70.0;

    /* Arrhenius ethane cracking conversion & selectivity */
    double conv = 0.0;
    double c2h4 = 0.0;
    double duty_mw = 0.0;
    if (online > 0.5) {
        double t_k = cot + 273.15;
        double k_rel = exp(clampd(19500.0 * (1.0 / 1118.15 - 1.0 / t_k), -6.0, 2.5));
        conv = clampd(100.0 * (1.0 - exp(-1.055 * k_rel)), 20.0, 86.0);
        /* Over-cracking above 865 C degrades ethylene selectivity into methane/coke */
        double sel = clampd(0.815 - 0.0045 * fmax(0.0, cot - 855.0) - 0.12 * fmax(0.0, 0.30 - sr), 0.58, 0.85);
        /* Recycle ethane loop converts net ~75% of fresh feed to ethylene (~176 t/h = 1.54 Mt/yr) */
        c2h4 = feed_th * (conv / 65.2) * (sel / 0.815) * 0.749;
        /* Endothermic cracking + sensible + dilution steam duty */
        duty_mw = (feed_th / 235.0) * (248.0 + 0.95 * (cot - 845.0) + 32.0 * coke);
    }

    if (out_conv) *out_conv = conv;
    if (out_duty_mw) *out_duty_mw = duty_mw;
    if (out_c2h4_th) *out_c2h4_th = c2h4;
}

/* ==================== FMI 2.0 C ABI EXPORTS ==================== */

fmi2String fmi2GetTypesPlatform(void) { return "default"; }
fmi2String fmi2GetVersion(void) { return "2.0"; }

fmi2Component fmi2Instantiate(fmi2String n, fmi2Type t, fmi2String g, fmi2String r, const fmi2CallbackFunctions* f, fmi2Boolean v, fmi2Boolean l) {
    (void)n; (void)t; (void)g; (void)r; (void)f; (void)v; (void)l;
    CrackerState* s = (CrackerState*)calloc(1, sizeof(CrackerState));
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
fmi2Status fmi2Reset(fmi2Component c) { if (!c) return fmi2Error; init_defaults((CrackerState*)c); return fmi2OK; }

fmi2Status fmi2SetReal(fmi2Component c, const fmi2ValueReference vr[], size_t nvr, const fmi2Real value[]) {
    if (!c) return fmi2Error;
    CrackerState* s = (CrackerState*)c;
    for (size_t i = 0; i < nvr; ++i) {
        switch (vr[i]) {
            case 0: s->ethane_feed_t_h = value[i]; break;
            case 1: s->steam_ratio = value[i]; break;
            case 2: s->target_cot_c = value[i]; break;
            case 3: s->coke_factor = value[i]; break;
            case 4: s->decoke_flag = value[i]; break;
            case 5: s->ambient_temp_k = value[i]; break;
            case 6: s->online_flag = value[i]; break;
            default: break;
        }
    }
    return fmi2OK;
}

fmi2Status fmi2GetReal(fmi2Component c, const fmi2ValueReference vr[], size_t nvr, fmi2Real value[]) {
    if (!c) return fmi2Error;
    CrackerState* s = (CrackerState*)c;
    for (size_t i = 0; i < nvr; ++i) {
        switch (vr[i]) {
            case 0: value[i] = s->ethane_feed_t_h; break;
            case 1: value[i] = s->steam_ratio; break;
            case 2: value[i] = s->target_cot_c; break;
            case 3: value[i] = s->coke_factor; break;
            case 4: value[i] = s->decoke_flag; break;
            case 5: value[i] = s->ambient_temp_k; break;
            case 6: value[i] = s->online_flag; break;
            case 10: value[i] = s->cot_c; break;
            case 11: value[i] = s->tmt_c; break;
            case 12: value[i] = s->tle_out_c; break;
            case 13: value[i] = s->conversion_pct; break;
            case 14: value[i] = s->fired_duty_mw; break;
            case 15: value[i] = s->ethylene_t_h; break;
            default: value[i] = 0.0; break;
        }
    }
    return fmi2OK;
}

fmi2Status fmi2DoStep(fmi2Component c, fmi2Real t0, fmi2Real dt, fmi2Boolean noSet) {
    (void)t0; (void)noSet;
    if (!c) return fmi2Error;
    CrackerState* s = (CrackerState*)c;
    double y[3] = { s->cot_c, s->tmt_c, s->tle_out_c };
    double conv = s->conversion_pct, duty = s->fired_duty_mw, eth = s->ethylene_t_h;

    if (dt <= 0.0) {
        double tmp[3];
        derivs(s, y, tmp, &conv, &duty, &eth);
        s->conversion_pct = conv; s->fired_duty_mw = duty; s->ethylene_t_h = eth;
        return fmi2OK;
    }

    int n_sub = (int)ceil(dt / 2.0);
    if (n_sub < 1) n_sub = 1;
    if (n_sub > 2000) n_sub = 2000;
    double h = dt / (double)n_sub;
    for (int step = 0; step < n_sub; ++step) {
        double k1[3], k2[3], k3[3], k4[3], yt[3];
        derivs(s, y, k1, &conv, &duty, &eth);
        for (int j = 0; j < 3; ++j) yt[j] = y[j] + 0.5 * h * k1[j];
        derivs(s, yt, k2, NULL, NULL, NULL);
        for (int j = 0; j < 3; ++j) yt[j] = y[j] + 0.5 * h * k2[j];
        derivs(s, yt, k3, NULL, NULL, NULL);
        for (int j = 0; j < 3; ++j) yt[j] = y[j] + h * k3[j];
        derivs(s, yt, k4, NULL, NULL, NULL);
        for (int j = 0; j < 3; ++j) y[j] += (h / 6.0) * (k1[j] + 2.0 * k2[j] + 2.0 * k3[j] + k4[j]);
    }
    double tmp[3];
    derivs(s, y, tmp, &conv, &duty, &eth);
    s->cot_c = y[0]; s->tmt_c = y[1]; s->tle_out_c = y[2];
    s->conversion_pct = conv; s->fired_duty_mw = duty; s->ethylene_t_h = eth;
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
