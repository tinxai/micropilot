"""Deterministic ODMR safety rules (simulator-specific limits). Hard failures => BLOCKED; nothing can override them."""
from __future__ import annotations

from .config import ODMR
from .microscope import odmr_physics as P
from .schemas import ActionProposal, SafetyCheck

ODMR_PARAM_TOOLS = {"set_laser_power", "set_mw_power", "set_freq_range", "set_n_points", "set_point_dwell", "set_averages"}


def _chk(rule, name, passed, detail, measured=None, limit=None, severity="hard"):
    return SafetyCheck(rule_id=rule, name=name, passed=passed, severity=severity, detail=detail, measured=measured, limit=limit)


def resulting(tool: str, a: dict, st: dict) -> dict:
    p = {"laser": st["laser_mw"], "mw": st["mw_dbm"], "f0": st["f_start_ghz"], "f1": st["f_stop_ghz"], "n": st["n_points"], "dwell": st["dwell_ms"], "avg": st["n_avg"]}
    m = {"set_laser_power": {"mw": "laser"}, "set_mw_power": {"dbm": "mw"}, "set_freq_range": {"start": "f0", "stop": "f1"}, "set_n_points": {"n": "n"},
         "set_point_dwell": {"ms": "dwell"}, "set_averages": {"n": "avg"}}.get(tool, {})
    for k, dst in m.items():
        if a.get(k) is not None:
            p[dst] = a[k]
    return p


def acq_energy(rp: dict) -> float:
    return P.energy_mj(rp["laser"], rp["n"], rp["dwell"], rp["avg"])


def predicted_dose(tool: str, a: dict, st: dict) -> float:
    return P.energy_mj(st["laser_mw"], st["n_points"], st["dwell_ms"], st["n_avg"]) if tool == "acquire_spectrum" else 0.0


def run_checks(tool: str, a: dict, ctx, proposal: ActionProposal | None) -> list[SafetyCheck]:
    st, L = ctx.state, ODMR
    out: list[SafetyCheck] = []
    ok_cap = ctx.capabilities.get("tools", {}).get(tool, False)
    out.append(_chk("R-CAP", "Instrument capability supported", ok_cap, f"{tool} is {'supported' if ok_cap else 'NOT supported'} by {ctx.capabilities.get('adapter')}"))
    if not ok_cap:
        return out
    rng = lambda v, lo, hi: v is not None and lo <= v <= hi
    if tool == "set_laser_power":
        v = a.get("mw"); out.append(_chk("R-LASER", "Laser power within hardware limit", rng(v, L.laser_min_mw, L.laser_max_mw), f"{v} mW, allowed [{L.laser_min_mw}, {L.laser_max_mw}]", v, L.laser_max_mw))
    if tool == "set_mw_power":
        v = a.get("dbm"); out.append(_chk("R-MW", "Microwave power within amplifier limit", rng(v, L.mw_min_dbm, L.mw_max_dbm), f"{v} dBm, allowed [{L.mw_min_dbm}, {L.mw_max_dbm}]", v, L.mw_max_dbm))
    if tool == "set_freq_range":
        s, e = a.get("start"), a.get("stop")
        ok = rng(s, L.freq_min_ghz, L.freq_max_ghz) and rng(e, L.freq_min_ghz, L.freq_max_ghz) and s is not None and e is not None and e > s
        out.append(_chk("R-FREQ", "Frequency range valid", ok, f"[{s}, {e}] GHz must lie in [{L.freq_min_ghz}, {L.freq_max_ghz}] with stop > start", f"[{s},{e}]", f"[{L.freq_min_ghz},{L.freq_max_ghz}]"))
    if tool == "set_n_points":
        v = a.get("n"); out.append(_chk("R-POINTS", "Number of points within limits", rng(v, L.points_min, L.points_max), f"{v} points, allowed [{L.points_min}, {L.points_max}]", v, L.points_max))
    if tool == "set_point_dwell":
        v = a.get("ms"); out.append(_chk("R-DWELL", "Per-point dwell within limits", rng(v, L.dwell_min_ms, L.dwell_max_ms), f"{v} ms, allowed [{L.dwell_min_ms}, {L.dwell_max_ms}]", v, L.dwell_max_ms))
    if tool == "set_averages":
        v = a.get("n"); out.append(_chk("R-AVG", "Number of averages within limits", rng(v, L.avg_min, L.avg_max), f"{v} sweeps, allowed [{L.avg_min}, {L.avg_max}]", v, L.avg_max))
    rp = resulting(tool, a, st)
    if tool in ODMR_PARAM_TOOLS | {"acquire_spectrum"}:
        rate = P.count_rate_mcps(rp["laser"])
        out.append(_chk("R-DETECTOR", "Photon count rate below detector damage threshold", rate <= L.detector_max_mcps,
                        f"laser {rp['laser']} mW gives ~{rate:.1f} Mcps; detector damage threshold {L.detector_max_mcps} Mcps", round(rate, 2), L.detector_max_mcps))
        hot = rp["laser"] > L.heating_laser_mw and rp["mw"] > L.heating_mw_dbm
        out.append(_chk("R-HEATING", "Valid laser / microwave power combination", not hot,
                        f"{rp['laser']} mW laser with {rp['mw']} dBm microwave (> {L.heating_laser_mw} mW and > {L.heating_mw_dbm} dBm overheats the sample)", f"{rp['laser']}mW/{rp['mw']}dBm", f"not both > {L.heating_laser_mw}mW & {L.heating_mw_dbm}dBm"))
    remaining, total = float(st["dose_remaining"]), float(st["dose_total"])
    reserve = L.dose_reserve_frac * total
    d = predicted_dose(tool, a, st)
    if d > 0:
        out.append(_chk("R-DOSE-CAP", "Acquisition energy within remaining laser-energy budget", d <= remaining and d <= L.max_dose_frac_of_remaining_per_action * remaining,
                        f"predicted {d:.0f} mJ vs remaining {remaining:.0f} (per-action cap {L.max_dose_frac_of_remaining_per_action:.0%})", round(d, 1), round(min(remaining, L.max_dose_frac_of_remaining_per_action * remaining), 1)))
    if tool in ODMR_PARAM_TOOLS | {"acquire_spectrum"}:
        e1 = acq_energy(rp)
        proj = e1 * max(1, ctx.planned_captures_remaining)
        if tool == "acquire_spectrum":
            proj = max(proj, d)
        out.append(_chk("R-DOSE-PLAN", "Projected plan energy leaves reserve", proj <= max(0.0, remaining - reserve),
                        f"{ctx.planned_captures_remaining} planned acquisition(s) at {rp['laser']} mW, {rp['n']} pts x {rp['dwell']} ms x {rp['avg']} avg = {proj:.0f} mJ projected; remaining {remaining:.0f}, reserve {reserve:.0f}",
                        round(proj, 1), round(max(0.0, remaining - reserve), 1)))
        T = P.acq_time_s(rp["n"], rp["dwell"], rp["avg"])
        out.append(_chk("R-TIMEOUT", "Predicted acquisition time within timeout", T <= L.max_acq_time_s, f"predicted {T:.1f} s vs limit {L.max_acq_time_s} s", round(T, 1), L.max_acq_time_s))
    out.append(_chk("R-BUSY", "No conflicting in-flight operation", st.get("status") not in ("acquiring",), f"instrument status = {st.get('status')}", st.get("status"), "idle"))
    if proposal is not None and tool in ODMR_PARAM_TOOLS and proposal.agent_id != "human":
        for o in ctx.open_proposals:
            if o.proposal_id != proposal.proposal_id and o.tool_name == tool and o.agent_id != proposal.agent_id and o.arguments != proposal.arguments \
                    and o.status.value in ("VALIDATING", "WAITING_FOR_APPROVAL", "EXECUTING"):
                out.append(_chk("R-CONFLICT", "No conflicting proposal from another agent", False, f"{o.agent_id} already has open {o.tool_name}({o.arguments})", o.proposal_id, "one open value per parameter"))
    c = ctx.constraints
    if c.get("no_increase_illumination") and tool == "set_laser_power" and a.get("mw", 0) > st["laser_mw"]:
        out.append(_chk("R-HUMAN-ILLUM", "Researcher constraint: do not increase laser power", False, f"researcher forbids raising laser power ({st['laser_mw']} -> {a.get('mw')} mW)", a.get("mw"), st["laser_mw"]))
    if proposal is not None and proposal.instrument_state_version != st["state_version"]:
        out.append(_chk("R-STALE", "Proposal based on current instrument state", False, f"proposal built on state v{proposal.instrument_state_version}, instrument is at v{st['state_version']}", proposal.instrument_state_version, st["state_version"], severity="advisory"))
    return out


def classify(tool: str, a: dict, ctx, checks) -> tuple[str, list[str]]:
    st, L = ctx.state, ODMR
    rp = resulting(tool, a, st)
    lvl, why = 0, []
    if tool == "set_laser_power" and rp["laser"] > L.elevated_laser_mw:
        lvl = max(lvl, 1); why.append(f"laser {rp['laser']} mW exceeds the elevated threshold {L.elevated_laser_mw} mW")
    if tool == "set_mw_power" and rp["mw"] > 5:
        lvl = max(lvl, 1); why.append(f"high microwave power {rp['mw']} dBm broadens lines and heats the sample")
    rem = max(1e-9, float(st["dose_remaining"]))
    d = predicted_dose(tool, a, st)
    if d > 0.25 * rem:
        lvl = max(lvl, 1); why.append(f"consumes {d / rem:.0%} of the remaining laser-energy budget")
    if d > 0.5 * rem:
        lvl = 2
    if tool == "acquire_spectrum":
        why.append("irreversible: laser energy delivered to the sample cannot be undone")
    if any((not c.passed) and c.severity == "hard" for c in checks):
        lvl = 2
    return ["low", "medium", "high"][lvl], why


def alternatives(tool: str, a: dict, ctx, checks) -> tuple[list[str], list[dict]]:
    st, L = ctx.state, ODMR
    failed = {c.rule_id for c in checks if not c.passed}
    texts, args = [], []
    if tool == "set_laser_power" and "R-DETECTOR" in failed:
        r_safe = 0.8 * L.detector_max_mcps
        safe = round(r_safe / (0.5 - r_safe / 100.0), 1)
        if safe > st["laser_mw"]:
            texts.append(f"Raise laser power only to {safe} mW (keeps the detector at about 80% of its damage threshold).")
            args.append({"tool": "set_laser_power", "arguments": {"mw": float(safe)}})
        texts.append("Gain signal by averaging more sweeps or a longer per-point dwell instead of more laser power.")
        n = int(max(st["n_avg"] * 4, 10)); 
        args.append({"tool": "set_averages", "arguments": {"n": n}})
    if tool in ("set_laser_power", "set_averages", "set_point_dwell", "set_n_points") and failed & {"R-DOSE-PLAN", "R-DOSE-CAP"}:
        texts.append("Reduce averages / points, or narrow the frequency range around the known resonances, to fit the laser-energy budget.")
    if "R-HEATING" in failed:
        texts.append("Lower the laser or microwave power so they are not both above the heating thresholds.")
    if "R-HUMAN-ILLUM" in failed:
        texts.append("Respect the researcher constraint: improve SNR with averages or dwell time instead.")
    if failed & {"R-LASER", "R-MW", "R-FREQ", "R-POINTS", "R-DWELL", "R-AVG"}:
        texts.append("Clamp the parameter to the permitted range shown in the failed check.")
    if "R-CAP" in failed:
        texts.append("This instrument does not support that operation.")
    return texts, args
