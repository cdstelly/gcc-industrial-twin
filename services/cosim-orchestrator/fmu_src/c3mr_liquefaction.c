/*
 * Gulf Coast Cyber — Native FMI 2.0 Co-Simulation FMU: C3MR Cryogenic LNG Liquefaction Train
 *
 * 3-State RK4 SI Co-Simulation FMU for Cheniere Sabine Pass LNG (TRAIN-1..6, 5.0 MTPA/train):
 *   1. Main Cryogenic Heat Exchanger (MCHE) Outlet Temp (`mche_out_c`, nominal -161.5 C)
 *   2. Mixed-Refrigerant Suction Pressure (`mr_suction_bar`, nominal 3.8 bar)
 *   3. K-502 MR Compressor Aerodynamic Surge Margin (`surge_margin_pct`, < 0% = SURGE)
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
    double feed_gas_mmscfd;
    double mr_comp_speed_pct;
    double mche_fouling_rf;
    double jt_valve_pct;
    double antisurge_valve_pct;
    double ambient_temp_k;
    double online_flag;

    /* States / Outputs (VR 10..15) */
    double mche_out_c;
    double mr_suction_bar;
    double surge_margin_pct;
    double mche_duty_mw;
    double end_flash_pct;
    double lng_prod_m3h;
} C3MRState;

static double clampd(double v, double lo, double hi) {
    if (v < lo) return lo;
    if (v > hi) return hi;
    return v;
}

static void init_defaults(C3MRState* s) {
    s->feed_gas_mmscfd = 735.0;
    s->mr_comp_speed_pct = 96.0;
    s->mche_fouling_rf = 0.0002;
    s->jt_valve_pct = 68.0;
    s->antisurge_valve_pct = 12.0;
    s->ambient_temp_k = 296.0;
    s->online_flag = 1.0;

    s->mche_out_c = -161.5;
    s->mr_suction_bar = 3.80;
    s->surge_margin_pct = 18.2;
    s->mche_duty_mw = 104.5;
    s->end_flash_pct = 6.1;
    s->lng_prod_m3h = 1320.0;
}

static void derivs(
    const C3MRState* s,
    const double y[3],
    double dy[3],
    double* out_duty,
    double* out_flash,
    double* out_lng
) {
    double t_mche = clampd(y[0], -170.0, 45.0);
    double p_suc = clampd(y[1], 1.2, 9.5);
    double sm = clampd(y[2], -35.0, 45.0);

    double online = (s->online_flag >= 0.5 && s->feed_gas_mmscfd > 10.0) ? 1.0 : 0.0;
    double feed = clampd(s->feed_gas_mmscfd, 0.0, 1000.0);
    double spd = clampd(s->mr_comp_speed_pct, 35.0, 110.0);
    double foul = clampd(s->mche_fouling_rf, 0.0, 0.005);
    double jt = clampd(s->jt_valve_pct, 5.0, 100.0);
    double asv = clampd(s->antisurge_valve_pct, 0.0, 100.0);
    double t_amb_c = clampd(s->ambient_temp_k - 273.15, -5.0, 50.0);

    double mche_tgt = t_amb_c;
    double psuc_tgt = 4.2;
    double sm_tgt = 25.0;
    double duty_mw = 0.0;
    double flash_pct = 0.0;
    double lng_m3h = 0.0;

    if (online > 0.5) {
        /* Ambient temperature reduces propane pre-cool air-fin rejection */
        double amb_penalty = fmax(0.0, t_amb_c - 22.0) * 0.24;
        /* Heavy-end freeze-out fouling & MR speed govern spiral-wound MCHE approach */
        double ua_ratio = (spd / 96.0) / (1.0 + foul * 1850.0);
        double eps = clampd((3.4 * ua_ratio) / (1.0 + 3.4 * ua_ratio), 0.25, 0.96);
        double t_cold_mr = -168.5 + fmax(0.0, 92.0 - spd) * 0.58 + amb_penalty;
        mche_tgt = -35.0 - eps * (-35.0 - t_cold_mr);

        psuc_tgt = clampd(3.80 + (100.0 - spd) * 0.025 + (t_mche + 161.5) * 0.04, 1.8, 7.5);
        sm_tgt = (spd - 72.0) * 0.85 + (asv * 0.42) - (100.0 - jt) * 0.35;

        double mdot_kg_s = feed * 0.2222;
        duty_mw = (mdot_kg_s * 3485.0 * fmax(0.0, -35.0 - t_mche)) / 1e6;
        flash_pct = clampd(6.1 + fmax(0.0, t_mche + 160.5) * 0.98, 4.2, 38.0);
        lng_m3h = ((mdot_kg_s * (1.0 - flash_pct / 100.0)) / 421.0) * 3600.0 * clampd(jt / 68.0, 0.25, 1.15);
    }

    dy[0] = (mche_tgt - t_mche) / 72.0;
    dy[1] = (psuc_tgt - p_suc) / 35.0;
    dy[2] = (sm_tgt - sm) / 18.0;

    if (out_duty) *out_duty = duty_mw;
    if (out_flash) *out_flash = flash_pct;
    if (out_lng) *out_lng = lng_m3h;
}

/* ==================== FMI 2.0 C ABI EXPORTS ==================== */
fmi2String fmi2GetTypesPlatform(void) { return "default"; }
fmi2String fmi2GetVersion(void) { return "2.0"; }
fmi2Component fmi2Instantiate(fmi2String n, fmi2Type t, fmi2String g, fmi2String r, const fmi2CallbackFunctions* f, fmi2Boolean v, fmi2Boolean l) {
    (void)n;(void)t;(void)g;(void)r;(void)f;(void)v;(void)l;
    C3MRState* s = (C3MRState*)calloc(1, sizeof(C3MRState));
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
fmi2Status fmi2Reset(fmi2Component c) { if (!c) return fmi2Error; init_defaults((C3MRState*)c); return fmi2OK; }

fmi2Status fmi2SetReal(fmi2Component c, const fmi2ValueReference vr[], size_t nvr, const fmi2Real value[]) {
    if (!c) return fmi2Error;
    C3MRState* s = (C3MRState*)c;
    for (size_t i = 0; i < nvr; ++i) {
        switch (vr[i]) {
            case 0: s->feed_gas_mmscfd = value[i]; break;
            case 1: s->mr_comp_speed_pct = value[i]; break;
            case 2: s->mche_fouling_rf = value[i]; break;
            case 3: s->jt_valve_pct = value[i]; break;
            case 4: s->antisurge_valve_pct = value[i]; break;
            case 5: s->ambient_temp_k = value[i]; break;
            case 6: s->online_flag = value[i]; break;
            default: break;
        }
    }
    return fmi2OK;
}

fmi2Status fmi2GetReal(fmi2Component c, const fmi2ValueReference vr[], size_t nvr, fmi2Real value[]) {
    if (!c) return fmi2Error;
    C3MRState* s = (C3MRState*)c;
    for (size_t i = 0; i < nvr; ++i) {
        switch (vr[i]) {
            case 0: value[i] = s->feed_gas_mmscfd; break;
            case 1: value[i] = s->mr_comp_speed_pct; break;
            case 2: value[i] = s->mche_fouling_rf; break;
            case 3: value[i] = s->jt_valve_pct; break;
            case 4: value[i] = s->antisurge_valve_pct; break;
            case 5: value[i] = s->ambient_temp_k; break;
            case 6: value[i] = s->online_flag; break;
            case 10: value[i] = s->mche_out_c; break;
            case 11: value[i] = s->mr_suction_bar; break;
            case 12: value[i] = s->surge_margin_pct; break;
            case 13: value[i] = s->mche_duty_mw; break;
            case 14: value[i] = s->end_flash_pct; break;
            case 15: value[i] = s->lng_prod_m3h; break;
            default: value[i] = 0.0; break;
        }
    }
    return fmi2OK;
}

fmi2Status fmi2DoStep(fmi2Component c, fmi2Real t0, fmi2Real dt, fmi2Boolean noSet) {
    (void)t0;(void)noSet;
    if (!c) return fmi2Error;
    C3MRState* s = (C3MRState*)c;
    double y[3] = { s->mche_out_c, s->mr_suction_bar, s->surge_margin_pct };
    double duty = s->mche_duty_mw, fl = s->end_flash_pct, lng = s->lng_prod_m3h;
    if (dt <= 0.0) {
        double tmp[3];
        derivs(s, y, tmp, &duty, &fl, &lng);
        s->mche_duty_mw = duty; s->end_flash_pct = fl; s->lng_prod_m3h = lng;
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
    derivs(s, y, tmp, &duty, &fl, &lng);
    s->mche_out_c = y[0]; s->mr_suction_bar = y[1]; s->surge_margin_pct = y[2];
    s->mche_duty_mw = duty; s->end_flash_pct = fl; s->lng_prod_m3h = lng;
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
