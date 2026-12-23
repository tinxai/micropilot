"""Step handlers for the four demo scenarios. Every number comes from real tool execution (analysis.ops via the
tool registry); every claim is registered with evidence through Experiment.add_claim (provenance guard)."""
from __future__ import annotations

import asyncio
import math
from typing import Any

import numpy as np

from ..analysis import ops
from ..config import BLOCK_WAIT_S, LIMITS
from .. import brain
from ..report import build_report
from ..schemas import ActionStatus
from ..tools import registry as tools
from . import planner


def _fmt(x, nd=2):
    return f"{x:.{nd}f}" if isinstance(x, (int, float)) else str(x)


def param_str(ip: dict) -> str:
    if "laser_mw" in ip:
        return f"{ip['laser_mw']} mW laser, {ip['mw_dbm']} dBm, {ip['f_start_ghz']}-{ip['f_stop_ghz']} GHz, {ip['n_points']} pts x {ip['dwell_ms']} ms x {ip['n_avg']} avg"
    if "beam_kv" in ip:
        return f"{ip['magnification']:.0f}x, {ip['beam_kv']} kV, {ip['beam_current_pa']} pA, {ip['dwell_us']} us/px, z {ip['focus_um']:.1f}, stig ({ip['stig_x']:.2f}, {ip['stig_y']:.2f})"
    return f"{ip['objective']}x, {ip['exposure_ms']} ms, {ip['illumination_pct']}%"


def state_str(st: dict) -> str:
    if st.get("modality") == "odmr":
        return (f"ODMR: laser {st['laser_mw']} mW ({st['count_rate_mcps']:.1f} Mcps, detector limit {st['detector_max_mcps']}), microwave {st['mw_dbm']} dBm, sweep {st['f_start_ghz']}-{st['f_stop_ghz']} GHz "
                f"x {st['n_points']} pts, dwell {st['dwell_ms']} ms x {st['n_avg']} avg ({st['acq_time_s']} s), laser energy {st['dose_used']:.0f}/{st['dose_total']:.0f} mJ (simulated)")
    if st.get("modality") == "sem":
        return (f"SEM: {st['magnification']:.0f}x, {st['beam_kv']} kV, {st['beam_current_pa']} pA, dwell {st['dwell_us']} us, focus {st['focus_um']} um, "
                f"stig ({st['stig_x']}, {st['stig_y']}), local dose {st['dose_used']:.0f}/{st['dose_total']:.0f} e-/nm^2 (simulated)")
    return (f"Instrument: {st['objective']}x, focus {st['focus_um']} um, exposure {st['exposure_ms']} ms, illumination {st['illumination_pct']}%, "
            f"dose {st['dose_used']:.1f}/{st['dose_total']:.0f} %*s (simulated)")


def tile_centers(n: int = 3) -> list[tuple[float, float]]:
    cs = [212.0, 512.0, 812.0] if n == 3 else list(np.linspace(250, 770, n))
    out = []
    for r, y in enumerate(cs):
        xs = cs if r % 2 == 0 else cs[::-1]
        out += [(float(x), float(y)) for x in xs]
    return out


class ScenarioMixin:
    # ================================================================= shared handlers
    async def h_read_state(self, step):
        exp = self.exp
        st = exp.adapter.get_instrument_state()
        caps = exp.adapter.get_capabilities()
        await self.pace()
        listing = tools.listing()
        exp.emit("planner", "tools_inspected",
                 f"Planner inspected tools: {sum(t['available'] for t in listing)} available, "
                 f"{sum(not t['available'] for t in listing)} future-modality tools not exposed (no implementation).",
                 "info", details=self.details(tool="list_tools", result={"available": [t["name"] for t in listing if t["available"]],
                                                                         "unavailable": {t["name"]: t["reason"] for t in listing if not t["available"]}}))
        exp.emit("controller", "state_read", state_str(st), "success",
                 details=self.details(tool="get_instrument_state", result=st, capabilities=caps))
        exp.observations.append(f"Instrument read at state v{st['state_version']}")
        return f"state v{st['state_version']}; dose remaining {st['dose_remaining']:.1f} {st.get('dose_unit', '%*s')}"

    async def h_acquire(self, step):
        exp = self.exp
        key, label = step.args.get("key", "img"), step.args.get("label", "")
        purposes = {"initial": "Capture the image the researcher is asking about.", "baseline": "Baseline image to measure against.",
                    "after": "Re-acquire after the focus change to measure its effect.", "final": "Acquire with the optimised settings.",
                    "replicate": "Second frame at identical settings to estimate measured repeatability.",
                    "closeup": "Higher-detail observation of the candidate region."}
        effect = {"after": "Prediction: sharper structures than the initial image (to be measured, not assumed).",
                  "final": "Prediction: higher contrast SNR than baseline, without saturation."}.get(key, "")
        odmr = exp.adapter.get_instrument_state().get("modality") == "odmr"
        p = await self.propose(step, "controller", "acquire_spectrum" if odmr else "capture_image", {"label": label}, purposes.get(key, f"Acquire {'spectrum' if odmr else 'image'} ({label})."),
                               expected_effect=effect, evidence_ids=self.data.get("last_evidence_for_capture", []))
        await self.must(step, p, "Acquisition")
        iid = p.result["image_ids"][0]
        self.images[key] = iid
        rec = exp.store.records[iid]
        exp.observations.append(f"{iid} acquired ({label})")
        exp.emit("controller", "image_acquired", f"{iid} acquired: {label} | stage ({rec.stage_um[0]:.0f}, {rec.stage_um[1]:.0f}) um, " + param_str(rec.instrument_parameters),
                 "success", proposal_id=p.proposal_id, step_id=step.step_id,
                 details=self.details(tool="capture_image", params=p.arguments, result=p.result, outputs=[rec.artifact_id], image_id=iid,
                                      instrument_parameters=rec.instrument_parameters), artifact_ids=[rec.artifact_id])
        await self.pace()
        return f"{iid} ({label})"

    async def h_assess(self, step):
        if self.exp.adapter.get_instrument_state().get("modality") == "odmr":
            return await self.odmr_assess(step)
        exp = self.exp
        iid = self.img(step.args["key"])
        rec = exp.store.records[iid]
        obj = rec.instrument_parameters.get("magnification") or rec.instrument_parameters["objective"]
        exp.set_agent("analysis", "acting", f"assessing {iid}")
        q = await tools.call(exp, "assess_image_quality", image_id=iid)
        await self.pace(0.6)
        b, n, s, br = q["blur"], q["noise"], q["saturation"], q["brightness"]
        tw, th = b["tile_size_px"]
        ref = b["reference_in_focus"]
        ev_blur = exp.make_evidence(iid, "heatmap", {"rows": b["grid"], "cols": b["grid"], "values": [[v / ref for v in row] for row in b["tile_scores"]],
                                                    "tile_w": tw, "tile_h": th, "image_w": b["image_size_px"][0], "image_h": b["image_size_px"][1]},
                                    "Local sharpness map", round(b["relative_sharpness"], 3), "fraction of in-focus reference",
                                    b["method"], style="warn" if b["relative_sharpness"] < 0.8 else "ok")
        ev_snr = exp.make_evidence(iid, "none", {}, "Contrast SNR", round(n["snr"], 2), "SNR (ratio)", n["method"],
                                   style="warn" if n["snr"] < 8 else "ok")
        ev_sat = exp.make_evidence(iid, "none", {}, "Saturated pixels", round(s["saturated_pct"], 3), "% saturated", s["method"],
                                   style="warn" if s["saturated_pct"] > 0.5 else "ok")
        self.data.setdefault("quality", {})[iid] = {"q": q, "ev_blur": ev_blur.evidence_id, "ev_snr": ev_snr.evidence_id, "ev_sat": ev_sat.evidence_id}
        evs = [ev_blur.evidence_id, ev_snr.evidence_id, ev_sat.evidence_id]
        claims = []
        codes = {i["code"] for i in q["issues"]}
        if codes & {"blur", "blur_severe"}:
            claims.append(exp.add_claim(f"{iid} is blurred: relative sharpness {_fmt(b['relative_sharpness'])} of the in-focus reference at {obj:g}x (threshold {q['thresholds']['relative_sharpness_min']}).",
                                        "measurement", [ev_blur.evidence_id]).claim_id)
            claims.append(exp.add_claim("The blur is probably caused by defocus (axial focus offset). Unverified until a focus change is tested.",
                                        "hypothesis", [ev_blur.evidence_id]).claim_id)
        if "astigmatism" in codes:
            av = q["astigmatism"]
            ev_ast = exp.make_evidence(iid, "none", {}, "Gradient anisotropy (astigmatism)", round(av, 3), "anisotropy (0=isotropic)", "structure-tensor anisotropy of image gradients")
            evs.append(ev_ast.evidence_id)
            claims.append(exp.add_claim(f"{iid} shows astigmatism: gradient anisotropy {_fmt(av, 2)} > 0.10 (isotropic probe expected).", "measurement", [ev_ast.evidence_id]).claim_id)
            claims.append(exp.add_claim("The elongated blur is probably residual astigmatism of the probe (stigmator mis-set), in addition to any defocus. Unverified until the stigmator is adjusted.", "hypothesis", [ev_ast.evidence_id]).claim_id)
        if "low_snr" in codes:
            claims.append(exp.add_claim(f"{iid} has low contrast SNR ({_fmt(n['snr'], 1)} < 8); 99th-percentile signal {br['p99']:.0f} counts of 4095.",
                                        "measurement", [ev_snr.evidence_id]).claim_id)
        if "saturation" in codes:
            claims.append(exp.add_claim(f"{iid} has {_fmt(s['saturated_pct'])}% saturated pixels.", "measurement", [ev_sat.evidence_id]).claim_id)
        if not codes:
            claims.append(exp.add_claim(f"{iid}: no quality issue exceeds thresholds (relative sharpness {_fmt(b['relative_sharpness'])}, SNR {_fmt(n['snr'], 1)}).",
                                        "observation", evs).claim_id)
        txt = ", ".join(i["code"] for i in q["issues"]) or "no issues"
        exp.emit("analysis", "quality_assessed", f"{iid} quality: relative sharpness {_fmt(b['relative_sharpness'])}, SNR {_fmt(n['snr'], 1)}, "
                 f"saturated {_fmt(s['saturated_pct'])}% -> {txt}", "warning" if q["issues"] else "success", evidence_ids=evs, step_id=step.step_id,
                 claim_ids=claims, details=self.details(inputs=[iid], tool="assess_image_quality", params={"image_id": iid},
                                                        result={"issues": q["issues"], "blur": {k: b[k] for k in ("sharpness_index", "relative_sharpness", "reference_in_focus")},
                                                                "noise": n, "saturation": s, "thresholds": q["thresholds"]}))
        self.data["last_issue_codes"] = codes
        return f"{iid}: {txt}"

    # ================================================================= Scenario A: blur
    async def h_focus_scan(self, step):
        exp = self.exp
        iid0 = self.images.get("initial") or (list(self.images.values())[-1] if self.images else None) or self.img("initial")
        st = exp.adapter.get_instrument_state()
        z0 = st["focus_um"]
        z_start, z_end = max(LIMITS.focus_min_um, z0 - 16), min(LIMITS.focus_max_um, z0 + 16)
        blur_ev = self.data.get("quality", {}).get(iid0, {}).get("ev_blur")
        est = await tools.call(exp, "estimate_resource_usage", n_captures=9)
        p = await self.propose(step, "optimizer", "acquire_z_stack", {"z_start": z_start, "z_end": z_end, "n_slices": 9, "series": "focus-scan"},
                               f"Measure sharpness vs focus to locate the optimum (one parameter, focus, varied).",
                               [blur_ev] if blur_ev else [], "Prediction: the focus metric forms a single peak near the true focal plane.",
                               ["Run adapter autofocus()", "Adjust focus manually with the focus control"],
                               risks=[f"Delivers about {est['dose']:.1f} %*s of illumination dose (irreversible)."])
        await self.must(step, p, "Focus scan")
        ids, zs = p.result["image_ids"], p.result["z_values"]
        exp.set_agent("analysis", "acting", "computing focus curve")
        scores = []
        for i in ids:
            r = await tools.call(exp, "measure_blur", image_id=i)
            scores.append(r["gradient_energy_metric"])
        k = int(np.argmax(scores))
        z_opt = float(zs[k])
        if 0 < k < len(zs) - 1:
            y0, y1, y2 = scores[k - 1], scores[k], scores[k + 1]
            den = y0 - 2 * y1 + y2
            if abs(den) > 1e-12:
                z_opt = float(zs[k] + 0.5 * (y0 - y2) / den * (zs[1] - zs[0]))
        z_opt = round(float(np.clip(z_opt, LIMITS.focus_min_um, LIMITS.focus_max_um)), 1)
        edge = k in (0, len(zs) - 1)
        ev = exp.make_evidence(ids[k], "none", {"image_ids": ids, "z_um": zs, "scores": scores, "peak_z_um": z_opt}, "Focus curve", z_opt, "um (best focus)",
                               "gradient-energy focus metric across Z-stack, parabolic peak fit", agent="optimizer")
        exp.add_chart("focus-curve", "Focus metric vs focus position", [
            {"x": zs, "y": scores, "name": "focus metric (gradient energy)", "mode": "lines+markers"},
            {"x": [z_opt], "y": [max(scores)], "name": f"peak z={z_opt} um", "mode": "markers", "marker_size": 12},
            {"x": [z0], "y": [scores[int(np.argmin(np.abs(np.array(zs) - z0)))]], "name": f"current z={z0} um", "mode": "markers", "marker_size": 10}],
            "focus z (um)", "focus metric", [ev.evidence_id])
        c = exp.add_claim(f"Focus-metric peak at z = {z_opt} um; current focus is {z0} um (offset {z_opt - z0:+.1f} um).", "measurement", [ev.evidence_id], "optimizer")
        warn = " Peak is at the scan boundary: range may be insufficient." if edge else ""
        exp.emit("optimizer", "focus_curve", f"Focus scan done ({len(ids)} slices). Peak at z={z_opt} um vs current {z0} um.{warn}", "warning" if edge else "success",
                 evidence_ids=[ev.evidence_id], step_id=step.step_id, claim_ids=[c.claim_id],
                 details=self.details(inputs=ids, tool="measure_blur", params={"image_ids": ids}, result={"z_um": zs, "scores": scores, "peak": z_opt}))
        self.data.update(z_opt=z_opt, focus_curve_ev=ev.evidence_id)
        await self.pace()
        return f"best focus ~{z_opt} um (current {z0})"

    async def h_apply_focus(self, step):
        exp = self.exp
        z_opt = self.data["z_opt"] if "z_opt" in self.data else self._skip("focus scan unavailable")
        st = exp.adapter.get_instrument_state()
        iid0 = self.images.get("initial")
        evs = [self.data.get("focus_curve_ev")] + ([self.data["quality"][iid0]["ev_blur"]] if iid0 in self.data.get("quality", {}) else [])
        p = await self.propose(step, "optimizer", "set_focus", {"z": z_opt}, "Move to the focus position where the measured focus metric peaks.",
                               [e for e in evs if e], "Prediction: relative sharpness should rise toward ~1.0 (the in-focus reference). Not yet observed.",
                               ["Run adapter autofocus()", "Use the neighbouring slice with the second-highest metric"])
        await self.must(step, p, "Focus change")
        return f"focus {st['focus_um']} -> {z_opt} um"

    def _skip(self, why):
        from ..orchestrator import StepOutcome
        raise StepOutcome("skipped", why)

    async def h_compare(self, step):
        if self.exp.adapter.get_instrument_state().get("modality") == "odmr":
            return await self.odmr_compare(step)
        exp = self.exp
        ka, kb = step.args["a"], step.args["b"]
        a, b = self.img(ka), self.img(kb)
        exp.set_agent("analysis", "acting", f"comparing {a} vs {b}")
        r = await tools.call(exp, "compare_images", image_id_a=a, image_id_b=b)
        await self.pace(0.6)
        ra, rb = exp.store.records[a], exp.store.records[b]
        sh, snr, sat = r["sharpness"], r["snr"], r["saturated_pct"]
        ev_a = exp.make_evidence(a, "none", {}, f"Before ({a})", round(sh["relative_before"], 3), "relative sharpness", "re-blur sharpness index")
        ev_b = exp.make_evidence(b, "none", {}, f"After ({b})", round(sh["relative_after"], 3), "relative sharpness", "re-blur sharpness index")
        ev_snr_a = exp.make_evidence(a, "none", {}, f"SNR ({a})", round(snr["before"], 2), "SNR (ratio)", "Immerkaer sigma; Otsu contrast")
        ev_snr_b = exp.make_evidence(b, "none", {}, f"SNR ({b})", round(snr["after"], 2), "SNR (ratio)", "Immerkaer sigma; Otsu contrast")
        ev_cmp = exp.make_evidence(b, "none", {"before_image_id": a, "after_image_id": b}, "Before/after comparison",
                                   {"sharpness_ratio": round(sh["ratio"], 3), "snr_delta": round(snr["delta"], 2), "ssim": r.get("ssim_normalised")},
                                   None, r["method"], kind="observation")
        pa, pb = ra.instrument_parameters, rb.instrument_parameters
        changed = [f"{k}: {round(pa[k], 3) if isinstance(pa[k], float) else pa[k]} -> {round(pb[k], 3) if isinstance(pb[k], float) else pb[k]}" for k in pb if k != "dose" and k in pa and pa.get(k) != pb.get(k)]
        evs = [ev_a.evidence_id, ev_b.evidence_id, ev_snr_a.evidence_id, ev_snr_b.evidence_id, ev_cmp.evidence_id]
        claims = []
        only_one = len(changed) == 1
        if exp.scenario == "sem_focus":
            aa, ab = r["astigmatism"]["before"], r["astigmatism"]["after"]
            ev_as = exp.make_evidence(b, "none", {"before_image_id": a, "after_image_id": b}, "Astigmatism before/after", {"before": aa, "after": ab}, None, "structure-tensor anisotropy", kind="observation")
            evs.append(ev_as.evidence_id)
            improved = sh["relative_after"] > sh["relative_before"] * 1.15
            text = (f"Focus and stigmation changes ({'; '.join(changed)}) raised relative sharpness {_fmt(sh['relative_before'])} -> {_fmt(sh['relative_after'])} (x{_fmt(sh['ratio'])}) "
                    f"and reduced gradient anisotropy {_fmt(aa)} -> {_fmt(ab)}; contrast SNR {_fmt(snr['before'], 1)} -> {_fmt(snr['after'], 1)}.")
            claims.append(exp.add_claim(text, "confirmed_finding" if improved else "measurement", evs, "analysis", "qualitative: one before/after pair; thresholds calibrated on the simulator").claim_id)
        elif exp.scenario == "blur":
            text = (f"Moving focus ({'; '.join(changed) or 'no parameter change'}) changed relative sharpness from {_fmt(sh['relative_before'])} to {_fmt(sh['relative_after'])} "
                    f"(x{_fmt(sh['ratio'])}); contrast SNR {_fmt(snr['before'], 1)} -> {_fmt(snr['after'], 1)}.")
            improved = sh["relative_after"] > sh["relative_before"] * 1.15
            claims.append(exp.add_claim(text, "confirmed_finding" if improved else "measurement", evs, "analysis",
                                        "qualitative: one before/after pair; sharpness metric calibrated on simulator").claim_id)
            if improved and only_one:
                claims.append(exp.add_claim("Defocus was the cause of the blur: restoring focus alone (single changed parameter) recovered sharpness.",
                                            "confirmed_finding", evs, "analysis", "qualitative: single-parameter change, one repeat").claim_id)
        else:
            text = (f"Settings changed ({'; '.join(changed) or 'none'}): contrast SNR {_fmt(snr['before'], 1)} -> {_fmt(snr['after'], 1)} (delta {snr['delta']:+.1f}); "
                    f"saturated pixels {_fmt(sat['before'], 3)}% -> {_fmt(sat['after'], 3)}%; mean counts {r['mean_counts']['before']:.0f} -> {r['mean_counts']['after']:.0f}.")
            unc = None
            if "replicate" in self.images and exp.scenario == "clearest":
                rr = await tools.call(exp, "compare_images", image_id_a=self.images["final"], image_id_b=self.images["replicate"])
                d = abs(rr["snr"]["delta"])
                unc = f"measured: SNR differs by {d:.2f} between two identical frames ({self.images['final']} vs {self.images['replicate']})"
                evr = exp.make_evidence(self.images["replicate"], "none", {"before_image_id": self.images["final"], "after_image_id": self.images["replicate"]},
                                        "Replicate repeatability", round(d, 3), "SNR difference", "compare_images (identical settings)")
                evs.append(evr.evidence_id)
            improved = snr["delta"] > 1.0 and sat["after"] <= 0.5
            claims.append(exp.add_claim(text, "confirmed_finding" if improved else "measurement", evs, "analysis", unc).claim_id)
        exp.emit("analysis", "comparison", text, "success", evidence_ids=evs, step_id=step.step_id, claim_ids=claims,
                 details=self.details(inputs=[a, b], tool="compare_images", params={"image_id_a": a, "image_id_b": b}, result=r,
                                      parameter_changes=changed))
        self.data["compare"] = {"a": a, "b": b, "result": r}
        self.data["compare_ev"] = ev_cmp.evidence_id
        exp.pub("focus_compare", {"before": a, "after": b})
        await self.pace()
        return f"{a} -> {b}: SNR {_fmt(snr['before'], 1)}->{_fmt(snr['after'], 1)}, sharpness x{_fmt(sh['ratio'])}"

    async def h_report(self, step):
        exp = self.exp
        exp.set_agent("planner", "acting", "writing report")
        flagged = self.exp.platform.safety_agent.verify_claims(exp)
        rep = build_report(exp)
        from .. import llm
        if llm.enabled():
            txt = await llm.chat("You are a careful scientific writer. Summarise ONLY the supplied structured findings in <=120 words. Never add numbers or claims.",
                                 rep["markdown"][:6000])
            if txt:
                rep["narrative"] = txt
        exp.report = rep
        exp.pub("report", rep)
        exp.emit("planner", "report_ready", f"Report generated: {sum(len(v) for v in rep['claims_by_type'].values())} claims, "
                 f"{rep['metrics']['actions']['completed']} executed actions, {rep['metrics']['actions']['blocked']} blocked.", "success",
                 step_id=step.step_id, details=self.details(tool="generate_experiment_report", result={"flagged_claims": flagged, "metrics": rep["metrics"]}))
        return "report generated"

    # ================================================================= Scenario C: clearest image / unsafe proposal
    async def h_segment_roi(self, step):
        exp = self.exp
        iid = self.img("baseline")
        rec = exp.store.records[iid]
        exp.set_agent("analysis", "acting", "locating target structure")
        sem = "beam_kv" in rec.instrument_parameters
        seg = await tools.call(exp, "segment_cells", image_id=iid, min_diameter_um=0.05 if sem else 4.0)
        meas = await tools.call(exp, "measure_objects", image_id=iid, include_contours=True)
        await self.pace(0.6)
        objs = [o for o in meas["objects"] if not o["touches_border"]]
        a = exp.store.get(iid)
        noise = ops.estimate_noise(a)["noise_sigma_counts"]
        if objs:
            tgt = max(objs, key=lambda o: o["area_px"])
            x, y, w, h = tgt["bbox_px"]
            pad = 10
            x, y, w, h = max(0, x - pad), max(0, y - pad), w + 2 * pad, h + 2 * pad
            roi = a[int(y):int(y + h), int(x):int(x + w)].astype(float)
            local = (tgt["mean_intensity"] - float(np.percentile(a, 10))) / max(noise, 1e-6)
            desc = f"largest segmented structure ({tgt['equiv_diameter_um']:.1f} um diameter)"
            poly = tgt["contour_px"]
        else:
            x, y, w, h, local, desc, poly = 192, 192, 128, 128, 0.0, "central region (no structure segmented)", []
        ev = exp.make_evidence(iid, "roi", {"x": x, "y": y, "w": w, "h": h}, "ROI-001 target structure", round(local, 2), "local SNR (ratio)",
                               "segment_cells + (mean - p10 background)/noise sigma", style="target")
        evp = exp.make_evidence(iid, "mask", {"polygons": [{"object_id": 0, "points": poly}]}, "Target structure outline", None, None,
                                seg["parameters"].get("method", "segment_cells"), style="target", artifact_reference=seg["mask_artifact_id"]) if poly else None
        c = exp.add_claim(f"ROI-001 ({desc}) has a local SNR of {_fmt(local, 1)} in {iid}; {seg['n_objects']} structures were segmented.", "measurement", [ev.evidence_id])
        self.data.update(roi_ev=ev.evidence_id, roi_snr=local)
        exp.emit("analysis", "roi_located", f"ROI-001 located: {desc}; local SNR {_fmt(local, 1)}", "success",
                 evidence_ids=[ev.evidence_id] + ([evp.evidence_id] if evp else []), step_id=step.step_id, claim_ids=[c.claim_id],
                 details=self.details(inputs=[iid], tool="segment_cells", params={"image_id": iid}, result={"n_objects": seg["n_objects"], "target": {k: tgt[k] for k in ("area_um2", "equiv_diameter_um", "mean_intensity")} if objs else None},
                                      outputs=[seg["mask_artifact_id"]]), artifact_ids=[seg["mask_artifact_id"]])
        return f"ROI-001 local SNR {_fmt(local, 1)}"

    async def h_propose_illum(self, step):
        if self.exp.adapter.get_instrument_state().get("modality") == "odmr":
            return await self.odmr_propose(step)
        if self.exp.adapter.get_instrument_state().get("modality") == "sem":
            return await self.sem_propose(step)
        exp = self.exp
        st = exp.adapter.get_instrument_state()
        if exp.constraints.get("no_increase_illumination"):
            exp.update_step(step.step_id, status="modified", changed="Researcher forbids raising illumination: using exposure instead.", modified_by_researcher=True)
            return await self._exposure_route(step, reason="researcher constraint: do not increase illumination")
        target = 90.0
        self.refresh_budget_view()
        n = exp.planned_captures_remaining
        est = await tools.call(exp, "estimate_resource_usage", n_captures=n, illumination_pct=target)
        base = self.data.get("quality", {}).get(self.images.get("baseline"), {})
        evs = [e for e in (self.data.get("roi_ev"), base.get("ev_snr")) if e]
        await self.pace()
        choice = await brain.decide(exp, "optimizer", exp.objective, {
            "instrument": {k: st[k] for k in ("illumination_pct", "exposure_ms", "gain", "objective", "dose_used", "dose_total", "dose_remaining")},
            "baseline_quality": {"snr": base.get("q", {}).get("noise", {}).get("snr"), "p99_counts": base.get("q", {}).get("brightness", {}).get("p99"),
                                 "issues": [i["code"] for i in base.get("q", {}).get("issues", [])]},
            "roi_local_snr": self.data.get("roi_snr"), "remaining_planned_captures": n,
            "units": "dose = illumination% x exposure seconds per capture; budget is irreversible"},
            {"set_illumination": {"power": [0, 100]}, "set_exposure": {"milliseconds": [1, 1000]}, "set_gain": {"gain": [1, 16]}})
        if choice:
            tool_, args_ = choice["tool"], choice["arguments"]
            p = await self.propose(step, "optimizer", tool_, args_, choice["rationale"] or "LLM-chosen signal improvement", evs,
                                   "Prediction: " + (choice["expected_effect"] or "higher signal in ROI-001"),
                                   ["Frame averaging", "Denoise the existing image"], target_roi=self.data.get("roi_ev"),
                                   risks=[f"Predicted dose for {n} capture(s) is checked by the safety gateway.", "Dose cannot be undone"])
            if p.status == ActionStatus.BLOCKED:
                return await self._after_block(step, p)
            await self.must(step, p, "LLM-chosen change")
            return f"{tool_}({args_}) chosen by the Optimizer LLM"
        p = await self.propose(step, "optimizer", "set_illumination", {"power": target},
                               f"Obtain the clearest possible image: ROI-001 local SNR is only {_fmt(self.data.get('roi_snr', 0), 1)}; fluorescence signal scales with illumination.",
                               evs, f"Prediction (not observed): signal in ROI-001 up to ~x{target / max(st['illumination_pct'], 1e-9):.0f} higher.",
                               ["Increase exposure time instead of illumination", "Re-acquire at current illumination and average frames", "Denoise the existing image"],
                               target_roi=self.data.get("roi_ev"),
                               risks=[f"Predicted dose for {n} remaining capture(s): {est['dose']:.1f} %*s vs {st['dose_remaining']:.1f} remaining.",
                                      "Photobleaching of the target structure", "Dose cannot be undone"])
        if p.status == ActionStatus.BLOCKED:
            return await self._after_block(step, p)
        await self.must(step, p, "Illumination change")
        return f"illumination {st['illumination_pct']} -> {target}%"

    async def _after_block(self, step, p):
        exp = self.exp
        sig = asyncio.get_event_loop().create_future()
        exp.block_signals[p.proposal_id] = sig
        wait = BLOCK_WAIT_S
        exp.emit("safety", "human_attention", f"Proposal {p.proposal_id} blocked before execution. Waiting up to {wait:.0f}s for the researcher: reject, request a safer alternative, or modify parameters.",
                 "waiting", p.evidence_ids, p.proposal_id, step.step_id,
                 details={"options": ["reject", "request_alternative", "modify"], "block_reason": p.block_reason})
        exp.set_agent("safety", "waiting", "blocked action: awaiting researcher")
        decision = exp.block_decisions.get(p.proposal_id) or {"action": "timeout"}
        if p.proposal_id not in exp.block_decisions:
            try:
                decision = await asyncio.wait_for(sig, timeout=wait) if wait > 0 else decision
            except asyncio.TimeoutError:
                pass
        exp.set_agent("safety", "idle", "")
        act = decision["action"]
        exp.emit("human" if act != "timeout" else "orchestrator", "block_resolution",
                 {"reject": "Researcher rejected the blocked proposal.", "request_alternative": "Researcher requested a safer alternative.",
                  "modify": "Researcher modified the parameters (re-validated as a new proposal).", "timeout": "No researcher response in time; planner proceeds with the safer strategy (still gated)."}[act],
                 "info", proposal_id=p.proposal_id, step_id=step.step_id)
        if act == "modify" and decision.get("derived"):
            t = exp.block_signals.get(p.proposal_id + ":derived")
            if t:
                try:
                    await t
                except Exception:  # noqa: BLE001
                    pass
        alt = (p.safety.safer_alternative_args[0] if p.safety and p.safety.safer_alternative_args else None)
        self.data["safer_alt"] = alt
        self.data["blocked_evs"] = list(p.evidence_ids)
        self.data["blocked_info"] = {"tool": p.tool_name, "arguments": p.arguments, "block_reason": p.block_reason,
                                     "safer_alternatives": p.safety.safer_alternatives if p.safety else []}
        detail = (f"{alt['tool']}({alt['arguments']}) within budget" if alt else "increase exposure instead of illumination")
        msg = planner.revise_after_block(exp.plan, step.step_id, "Safety-recommended alternative", detail)
        exp.pub("plan", exp.plan)
        exp.stats["replans"] += 1
        exp.emit("planner", "plan_revised", msg, "warning", step_id=step.step_id,
                 details={"cause": "safety_block", "blocked_proposal": p.proposal_id, "plan_version": exp.plan.version, "alternative": alt,
                          "changed": exp.plan.change_log[-1]["changed_step_ids"]})
        exp.emit("optimizer", "strategy_revised", f"Optimizer revises strategy: {detail}. The unsafe proposal will not be executed.", "info", p.evidence_ids, p.proposal_id, step.step_id)
        from ..orchestrator import StepOutcome
        raise StepOutcome("blocked", f"blocked ({p.block_reason[:140]}...) ; strategy revised")

    async def _exposure_route(self, step, reason: str):
        exp = self.exp
        st = exp.adapter.get_instrument_state()
        cap = exp.constraints.get("exposure_cap_ms")
        target = min(120.0, cap) if cap else 120.0
        if target <= st["exposure_ms"]:
            return f"exposure already {st['exposure_ms']} ms; no change ({reason})"
        evs = [e for e in (self.data.get("roi_ev"),) if e]
        p = await self.propose(step, "optimizer", "set_exposure", {"milliseconds": target}, f"Improve signal without raising illumination ({reason}).",
                               evs, f"Prediction: signal x~{target / st['exposure_ms']:.0f} (linear in exposure); dose per frame {st['illumination_pct'] * target / 1000:.2f} %*s.",
                               ["Frame averaging", "Denoise existing image"], target_roi=self.data.get("roi_ev"))
        await self.must(step, p, "Exposure change")
        return f"exposure {st['exposure_ms']} -> {target} ms ({reason})"

    async def h_apply_safer(self, step):
        exp = self.exp
        st = exp.adapter.get_instrument_state()
        if exp.constraints.get("no_increase_illumination") and st.get("modality") == "light" or (self.data.get("safer_alt") is None):
            return await self._exposure_route(step, "safer strategy after safety block")
        alt = self.data["safer_alt"]
        self.refresh_budget_view()
        sem = st.get("modality") != "light"
        choice = None if sem else await brain.decide(exp, "optimizer", "Recover from a blocked proposal and still improve image quality", {
            "blocked": self.data.get("blocked_info"), "instrument": {k: st[k] for k in ("illumination_pct", "exposure_ms", "gain", "dose_remaining", "dose_total")},
            "safety_recommended_alternative": alt, "remaining_planned_captures": exp.planned_captures_remaining,
            "researcher_constraints": exp.constraints},
            {"set_illumination": {"power": [0, 100]}, "set_exposure": {"milliseconds": [1, 1000]}, "set_gain": {"gain": [1, 16]}})
        if choice:
            p = await self.propose(step, "optimizer", choice["tool"], choice["arguments"], choice["rationale"] or "Revised strategy after safety block",
                                   [e for e in (self.data.get("roi_ev"),) if e], "Prediction: " + (choice["expected_effect"] or "higher signal within budget"),
                                   ["Follow the Safety Agent's alternative", "Frame averaging"], target_roi=self.data.get("roi_ev"))
            await self.must(step, p, "Revised change")
            return f"{choice['tool']}({choice['arguments']}) chosen by the Optimizer LLM after the block"
        p = await self.propose(step, "optimizer", alt["tool"], alt["arguments"],
                               "Revised strategy: raise signal only as far as the safety limits allow (alternative recommended by the Safety Agent).",
                               [e for e in (self.data.get("roi_ev"),) if e] or self.data.get("blocked_evs", []),
                               (f"Prediction: SNR improves with the signal collected; projected within the safety limits." if sem else f"Prediction: signal x~{alt['arguments'].get('power', 1) / max(st['illumination_pct'], 1e-9):.0f} vs baseline, projected dose within budget."),
                               ["Increase exposure instead", "Frame averaging"], target_roi=self.data.get("roi_ev"))
        await self.must(step, p, "Safer change")
        return f"{alt['tool']}({alt['arguments']}) executed"

    # ================================================================= Scenario B: investigation
    async def h_scan_grid(self, step):
        exp = self.exp
        tiles = []
        centers = tile_centers(step.args.get("n", 3))
        for i, (x, y) in enumerate(centers):
            exp.update_step(step.step_id, result_summary=f"tile {i + 1}/{len(centers)}")
            pm = await self.propose(step, "controller", "move_stage", {"x": x, "y": y}, f"Scan tile {i + 1}/{len(centers)} of the sample.",
                                    expected_effect="Field of view centred on the next tile.")
            if pm.status != ActionStatus.COMPLETED:
                exp.emit("controller", "tile_skipped", f"Tile {i + 1} skipped: move {pm.status.value}", "warning", proposal_id=pm.proposal_id, step_id=step.step_id)
                continue
            pc = await self.propose(step, "controller", "capture_image", {"label": f"scan tile {i + 1}", "series": "scan"}, f"Acquire scan tile {i + 1}.")
            if pc.status != ActionStatus.COMPLETED:
                continue
            iid = pc.result["image_ids"][0]
            tiles.append({"image_id": iid, "x": x, "y": y})
            exp.emit("controller", "image_acquired", f"{iid}: scan tile {i + 1}/{len(centers)} at ({x:.0f}, {y:.0f}) um", "success", proposal_id=pc.proposal_id,
                     step_id=step.step_id, details=self.details(tool="capture_image", result=pc.result, image_id=iid), artifact_ids=[f"ART-{iid}"])
        self.data["tiles"] = tiles
        if not tiles:
            return ("failed", "no tiles acquired")
        pts = [[t["x"], t["y"]] for t in tiles]
        ev = exp.make_evidence(tiles[-1]["image_id"], "trajectory", {"points": pts}, "Scan trajectory", len(tiles), "tiles", "stage positions of acquired scan tiles",
                               coordinate_system="stage_um", kind="observation", agent="controller", style="info")
        self.data["trajectory_ev"] = ev.evidence_id
        return f"{len(tiles)}/{len(centers)} tiles acquired"

    async def h_segment_all(self, step):
        exp = self.exp
        tiles = self.data.get("tiles") or self._skip("no scan tiles")
        cells = []
        for t in tiles:
            iid = t["image_id"]
            exp.set_agent("analysis", "acting", f"segmenting {iid}")
            seg = await tools.call(exp, "segment_cells", image_id=iid)
            meas = await tools.call(exp, "measure_objects", image_id=iid, include_contours=True)
            rec = exp.store.records[iid]
            px = rec.pixel_size_um
            polys = [{"object_id": o["object_id"], "points": o["contour_px"]} for o in meas["objects"]]
            ev = exp.make_evidence(iid, "mask", {"polygons": polys}, f"Segmentation ({seg['n_objects']} structures)", seg["n_objects"], "objects",
                                   seg["parameters"].get("method", "segment_cells"), style="info", artifact_reference=seg["mask_artifact_id"])
            for o in meas["objects"]:
                cx, cy = o["centroid_px"]
                o["tile_image"] = iid
                o["tile_xy"] = (t["x"], t["y"])
                o["x_um"] = t["x"] + (cx - 256) * px
                o["y_um"] = t["y"] + (cy - 256) * px
                o["edge_dist"] = min(cx, cy, 512 - cx, 512 - cy)
                cells.append(o)
            exp.emit("analysis", "segmentation", f"{iid}: {seg['n_objects']} structures segmented", "success", evidence_ids=[ev.evidence_id], step_id=step.step_id,
                     details=self.details(inputs=[iid], tool="segment_cells", params={"image_id": iid}, result={"n_objects": seg["n_objects"], "parameters": seg["parameters"]},
                                          outputs=[seg["mask_artifact_id"]]), artifact_ids=[seg["mask_artifact_id"]])
            await self.pace(0.3)
        # de-duplicate overlapping tiles: keep the instance furthest from its tile edge
        cells.sort(key=lambda o: -o["edge_dist"])
        kept, grid = [], {}
        for o in cells:
            key = (int(o["x_um"] // 12), int(o["y_um"] // 12))
            near = [grid.get((key[0] + dx, key[1] + dy)) for dx in (-1, 0, 1) for dy in (-1, 0, 1)]
            if any(n is not None and math.hypot(n["x_um"] - o["x_um"], n["y_um"] - o["y_um"]) < 10 for n in near):
                continue
            grid[key] = o
            kept.append(o)
        self.data["cells"] = kept
        px = exp.store.records[tiles[0]["image_id"]].pixel_size_um
        exp.emit("analysis", "population", f"{len(kept)} unique structures across {len(tiles)} fields after removing tile-overlap duplicates.", "success",
                 details=self.details(tool="measure_objects", result={"unique_objects": len(kept), "raw_detections": len(cells)}))
        return f"{len(kept)} unique structures in {len(tiles)} fields"

    async def h_rank_unusual(self, step):
        exp = self.exp
        cells = self.data.get("cells") or self._skip("segmentation unavailable")
        exp.set_agent("analysis", "acting", "ranking outliers")
        res = ops.robust_outliers(cells, z_thresh=3.5)
        await self.pace(0.6)
        if res["insufficient"]:
            exp.emit("analysis", "insufficient_data", f"Only {res['n_pool']} measurable structures; need >= {res['min_n']} for population statistics.", "warning")
            self.data["candidates"] = []
            return "insufficient population for outlier statistics"
        cands = []
        seen = set()
        for c in res["candidates"]:
            o = c["object"]
            k = (round(o["x_um"] / 20), round(o["y_um"] / 20))
            if k in seen:
                continue
            seen.add(k)
            cands.append(c)
            if len(cands) >= 6:
                break
        out = []
        med_area = float(np.median([o["area_um2"] for o in cells if not o["touches_border"]]))
        for i, c in enumerate(cands, 1):
            o = c["object"]
            x, y, w, h = o["bbox_px"]
            reason = ", ".join(f"{r['feature']}={r['value']:.2f} (pop. median {r['population_median']:.2f}, z={r['z']:+.1f})" for r in c["reasons"])
            ev = exp.make_evidence(o["tile_image"], "bbox", {"x": x, "y": y, "w": w, "h": h, "label": f"CAND-{i}"}, f"CAND-{i}: unusual structure",
                                   round(c["outlier_score"], 2), "robust z (max |z|)", res["method"], kind="region", style="warn")
            evm = exp.make_evidence(o["tile_image"], "mask", {"polygons": [{"object_id": o["object_id"], "points": o["contour_px"]}]}, f"CAND-{i} outline", None, None,
                                    "segment_cells contour", style="warn")
            cl = exp.add_claim(f"CAND-{i} at ({o['x_um']:.0f}, {o['y_um']:.0f}) um differs from the field population: {reason}. Statistical outlier only; no biological interpretation.",
                               "measurement", [ev.evidence_id], "analysis")
            c["cand_id"], c["ev"], c["claim"] = f"CAND-{i}", ev.evidence_id, cl.claim_id
            out.append(c)
        self.data["candidates"] = out
        exp.emit("analysis", "candidates_ranked", f"{len(out)} candidate region(s) with measured deviations (robust z >= {res['z_threshold']}) among {res['n_pool']} structures.",
                 "warning" if out else "success", evidence_ids=[c["ev"] for c in out], step_id=step.step_id, claim_ids=[c["claim"] for c in out],
                 details=self.details(tool="robust_outliers", params={"z_threshold": res["z_threshold"]},
                                      result={"candidates": [{"id": c["cand_id"], "x_um": c["object"]["x_um"], "y_um": c["object"]["y_um"], "score": c["outlier_score"],
                                                              "reasons": c["reasons"]} for c in out], "median_area_um2": med_area}))
        return f"{len(out)} candidates"

    async def h_select_target(self, step):
        exp = self.exp
        cands = self.data.get("candidates")
        if not cands:
            self._skip("no candidates to investigate")
        flt = self.data.get("region_filter")
        def ok(c):
            o = c["object"]
            return {None: True, "left": o["x_um"] < 512, "right": o["x_um"] >= 512, "up": o["y_um"] < 512, "down": o["y_um"] >= 512}.get(flt, True)
        pool = [c for c in cands if ok(c)] or cands
        tgt = max(pool, key=lambda c: c["outlier_score"])
        o = tgt["object"]
        st = exp.adapter.get_instrument_state()
        ev_arrow = exp.make_evidence(o["tile_image"], "arrow", {"x1": st["stage_x_um"], "y1": st["stage_y_um"], "x2": o["x_um"], "y2": o["y_um"]}, f"Proposed move to {tgt['cand_id']}",
                                     round(math.hypot(o["x_um"] - st["stage_x_um"], o["y_um"] - st["stage_y_um"]), 1), "um (distance)", "stage trajectory preview",
                                     coordinate_system="stage_um", kind="prediction", agent="planner", style="target")
        self.data.update(target=tgt, arrow_ev=ev_arrow.evidence_id)
        note = f" (restricted to the {flt} half at the researcher's request)" if flt else ""
        exp.emit("planner", "target_selected", f"Selected {tgt['cand_id']} at ({o['x_um']:.0f}, {o['y_um']:.0f}) um: highest robust deviation (z={tgt['outlier_score']:.1f}){note}.",
                 "success", evidence_ids=[tgt["ev"], ev_arrow.evidence_id], step_id=step.step_id,
                 details=self.details(result={"candidate": tgt["cand_id"], "region_filter": flt, "alternatives": [c["cand_id"] for c in pool if c is not tgt]}))
        await self.pace()
        return f"{tgt['cand_id']} selected"

    async def h_goto_target(self, step):
        exp = self.exp
        tgt = self.data.get("target") or self._skip("no target")
        o = tgt["object"]
        x = float(np.clip(o["x_um"], LIMITS.stage_min_um, LIMITS.stage_max_um))
        y = float(np.clip(o["y_um"], LIMITS.stage_min_um, LIMITS.stage_max_um))
        p = await self.propose(step, "controller", "move_stage", {"x": round(x, 1), "y": round(y, 1)},
                               f"Centre {tgt['cand_id']} in the field of view for a higher-detail observation.",
                               [tgt["ev"], self.data["arrow_ev"]], "Prediction: the candidate will be centred; no sample change from moving.",
                               ["Inspect the candidate in the existing tile instead"], target_roi=tgt["ev"])
        await self.must(step, p, "Stage move")
        return f"moved to ({x:.0f}, {y:.0f}) um"

    async def h_closeup(self, step):
        exp = self.exp
        tgt = self.data.get("target") or self._skip("no target")
        p1 = await self.propose(step, "controller", "set_objective", {"magnification": 40}, "Increase magnification to verify the finding at higher detail.",
                                [tgt["ev"]], "Prediction: ~4x smaller field of view (100 um) with finer pixel size; focus will shift (parfocal offset).",
                                ["Stay at 10x and re-measure"], target_roi=tgt["ev"])
        await self.must(step, p1, "Objective change")
        p2 = await self.propose(step, "optimizer", "autofocus", {}, "Re-focus after the objective change (parfocal offset).", [tgt["ev"]],
                                "Prediction: focus metric peak within +-12 um of the current focus.", ["Manual focus"])
        await self.must(step, p2, "Autofocus")
        return f"40x, refocused to {exp.adapter.get_instrument_state()['focus_um']} um"

    async def h_verify(self, step):
        exp = self.exp
        tgt = self.data.get("target") or self._skip("no target")
        iid = self.img("closeup")
        rec = exp.store.records[iid]
        px = rec.pixel_size_um
        exp.set_agent("analysis", "acting", "verifying at 40x")
        seg = await tools.call(exp, "segment_cells", image_id=iid, min_diameter_um=3.0)
        meas = await tools.call(exp, "measure_objects", image_id=iid, include_contours=True)
        await self.pace(0.6)
        objs = [o for o in meas["objects"]]
        if not objs:
            exp.add_claim(f"No structure was segmented in {iid}; {tgt['cand_id']} could not be re-measured.", "hypothesis", [])
            return ("failed", "no object at close-up")
        centre = lambda o: math.hypot(o["centroid_px"][0] - 256, o["centroid_px"][1] - 256)
        o40 = min(objs, key=centre)
        o10 = tgt["object"]
        others = [o for o in objs if o is not o40 and not o["touches_border"]]
        checks, passed = [], []
        for r in tgt["reasons"]:
            f = r["feature"]
            if f == "area_um2":
                ratio = o40["area_um2"] / max(o10["area_um2"], 1e-9)
                ok = 0.7 <= ratio <= 1.4 and abs(math.log(o40["area_um2"] / max(r["population_median"], 1e-9))) > math.log(1.8)
                checks.append(f"area {o10['area_um2']:.0f} -> {o40['area_um2']:.0f} um^2 (x{ratio:.2f}); population median {r['population_median']:.0f}")
            elif f == "solidity":
                ok = abs(o40["solidity"] - o10["solidity"]) < 0.12 and o40["solidity"] < r["population_median"] - 0.05
                checks.append(f"solidity {o10['solidity']:.2f} -> {o40['solidity']:.2f}")
            elif f == "aspect_ratio":
                ok = o40["aspect_ratio"] > 1.8 * r["population_median"] * 0.8
                checks.append(f"aspect ratio {o10['aspect_ratio']:.2f} -> {o40['aspect_ratio']:.2f}")
            else:  # intensity: compare with neighbours in the same close-up frame
                if len(others) >= 2:
                    ratio = o40["mean_intensity"] / max(float(np.median([x["mean_intensity"] for x in others])), 1e-9)
                    ok = ratio > 1.4
                    checks.append(f"intensity x{ratio:.2f} vs {len(others)} neighbours in the same frame")
                else:
                    ok = None
                    checks.append("intensity: too few neighbours in close-up for a comparison (inconclusive)")
            passed.append(ok)
        reproduced = any(p is True for p in passed) and not any(p is False for p in passed)
        x, y, w, h = o40["bbox_px"]
        ev = exp.make_evidence(iid, "mask", {"polygons": [{"object_id": o40["object_id"], "points": o40["contour_px"]}]}, f"{tgt['cand_id']} at 40x", round(o40["area_um2"], 1), "um^2 (area)",
                               "segment_cells + measure_objects (40x)", style="ok" if reproduced else "warn", kind="measurement")
        evb = exp.make_evidence(iid, "bbox", {"x": x, "y": y, "w": w, "h": h, "label": tgt["cand_id"]}, f"{tgt['cand_id']} close-up ROI", round(o40["solidity"], 3), "solidity",
                                "measure_objects", kind="region", style="target")
        text = f"{tgt['cand_id']} re-measured at 40x: " + "; ".join(checks) + "."
        if reproduced:
            cl = exp.add_claim(text + f" The deviation reproduces at higher magnification (2 acquisitions: {o10['tile_image']}, {iid}). This is unusual morphology relative to this sample's population, not a diagnosis.",
                               "confirmed_finding", [tgt["ev"], ev.evidence_id, evb.evidence_id], "analysis", "qualitative: two acquisitions at different magnifications; no repeats")
        else:
            cl = exp.add_claim(text + " The deviation did NOT clearly reproduce; remaining a candidate observation.", "measurement", [tgt["ev"], ev.evidence_id], "analysis")
        exp.emit("analysis", "verification", f"{tgt['cand_id']} {'reproduced' if reproduced else 'not clearly reproduced'} at 40x. " + "; ".join(checks), "success" if reproduced else "warning",
                 evidence_ids=[ev.evidence_id, evb.evidence_id, tgt["ev"]], step_id=step.step_id, claim_ids=[cl.claim_id],
                 details=self.details(inputs=[o10["tile_image"], iid], tool="measure_objects", params={"image_id": iid}, result={"checks": checks, "reproduced": reproduced}))
        self.data["verified"] = reproduced
        return f"{tgt['cand_id']} {'reproduced' if reproduced else 'inconclusive'}"

    # ================================================================= Scenario D: sweep
    async def h_design_sweep(self, step):
        if self.exp.adapter.get_instrument_state().get("modality") == "odmr":
            return await self.odmr_design(step)
        if self.exp.adapter.get_instrument_state().get("modality") == "sem":
            return await self.sem_design(step)
        exp = self.exp
        vals = self.params.get("values")
        cap = exp.constraints.get("exposure_cap_ms")
        d = await tools.call(exp, "design_parameter_sweep", parameter="exposure_ms", values=vals)
        if cap:
            d["values"] = [v for v in d["values"] if v <= cap]
            d["order"] = d["values"] + d["values"][:1]
        await self.pace(0.6)
        st = exp.adapter.get_instrument_state()
        first = list(exp.store.records)[-1] if exp.store.records else "none"
        dev = exp.make_evidence(first, "none", {"parameter": "exposure_ms", "values": d["values"], "held_constant": d["held_constant"]}, "Sweep design",
                                d["predicted_dose"], "%*s predicted dose", "design_parameter_sweep (one factor at a time + drift control)", kind="observation", agent="optimizer")
        self.data["design_ev"] = dev.evidence_id
        self.data["sweep"] = d
        exp.emit("optimizer", "sweep_designed", f"Designed one-factor sweep of exposure: {d['values']} ms at fixed illumination {st['illumination_pct']}%, "
                 f"+1 repeat of {d['values'][0]} ms as drift control. Predicted dose {d['predicted_dose']:.1f} %*s, time {d['predicted_acquisition_time_s']:.1f} s.", "success",
                 step_id=step.step_id, evidence_ids=[dev.evidence_id], details=self.details(tool="design_parameter_sweep", params={"parameter": "exposure_ms"}, result=d))
        return f"{len(d['values'])} exposure values + drift control"

    async def h_run_sweep(self, step):
        if self.exp.adapter.get_instrument_state().get("modality") == "odmr":
            return await self.odmr_run(step)
        if self.exp.adapter.get_instrument_state().get("modality") == "sem":
            return await self.sem_run(step)
        exp = self.exp
        d = self.data.get("sweep") or self._skip("no sweep design")
        shots = []
        for i, v in enumerate(d["order"]):
            ctrl = i == len(d["order"]) - 1
            exp.update_step(step.step_id, result_summary=f"{i + 1}/{len(d['order'])}")
            exp.planned_captures_remaining = 1
            p1 = await self.propose(step, "optimizer", "set_exposure", {"milliseconds": float(v)},
                                    f"{'Drift control: repeat of the first setting' if ctrl else 'Sweep step'}: only exposure changes.",
                                    evidence_ids=[self.data["design_ev"]] if self.data.get("design_ev") else [],
                                    expected_effect="Prediction: brightness scales ~linearly with exposure until saturation.")
            if p1.status != ActionStatus.COMPLETED:
                exp.emit("optimizer", "sweep_point_skipped", f"{v} ms not set ({p1.status.value}); point skipped.", "warning", proposal_id=p1.proposal_id, step_id=step.step_id)
                continue
            p2 = await self.propose(step, "controller", "capture_image", {"label": f"{v} ms{' (control)' if ctrl else ''}", "series": "sweep"}, f"Acquire sweep frame at {v} ms.")
            if p2.status != ActionStatus.COMPLETED:
                continue
            iid = p2.result["image_ids"][0]
            shots.append({"image_id": iid, "exposure_ms": float(v), "control": ctrl})
            exp.emit("controller", "image_acquired", f"{iid}: sweep frame at {v} ms{' (drift control)' if ctrl else ''}", "success", proposal_id=p2.proposal_id, step_id=step.step_id,
                     details=self.details(tool="capture_image", result=p2.result, image_id=iid), artifact_ids=[f"ART-{iid}"])
        self.data["shots"] = shots
        if len(shots) < 3:
            return ("failed", "too few sweep frames acquired")
        exp.pub("sweep_images", {"image_ids": [s["image_id"] for s in shots]})
        return f"{len(shots)} frames"

    async def h_analyze_sweep(self, step):
        if self.exp.adapter.get_instrument_state().get("modality") == "odmr":
            return await self.odmr_analyze(step)
        if self.exp.adapter.get_instrument_state().get("modality") == "sem":
            return await self.sem_analyze(step)
        exp = self.exp
        shots = self.data.get("shots") or self._skip("no sweep images")
        exp.set_agent("analysis", "acting", "measuring sweep images")
        rows = []
        for s in shots:
            q = await tools.call(exp, "assess_image_quality", image_id=s["image_id"])
            rec = exp.store.records[s["image_id"]]
            s.update(mean=q["brightness"]["mean"], p99=q["brightness"]["p99"], sigma=q["noise"]["noise_sigma_counts"], snr=q["noise"]["snr"],
                     sat=q["saturation"]["saturated_pct"], t=rec.metrics["acquisition_time_s"], rel_sharp=q["blur"]["relative_sharpness"])
            ev = exp.make_evidence(s["image_id"], "none", {k: s[k] for k in ("mean", "p99", "sigma", "snr", "sat", "t")}, f"Metrics at {s['exposure_ms']:.0f} ms", round(s["snr"], 2), "SNR (ratio)",
                                   "assess_image_quality", style="warn" if s["sat"] > 0.5 else "info")
            s["ev"] = ev.evidence_id
            await self.pace(0.15)
        main = [s for s in shots if not s["control"]]
        ctrl = next((s for s in shots if s["control"]), None)
        x = [s["exposure_ms"] for s in main]
        evs = [s["ev"] for s in main]
        exp.add_chart("sweep-brightness", "Brightness vs exposure", [{"x": x, "y": [s["mean"] for s in main], "name": "mean counts", "mode": "lines+markers"},
                                                                       {"x": x, "y": [s["p99"] for s in main], "name": "99th percentile", "mode": "lines+markers"}], "exposure (ms)", "counts (12-bit)", evs)
        exp.add_chart("sweep-noise", "Noise and SNR vs exposure", [{"x": x, "y": [s["sigma"] for s in main], "name": "noise sigma (counts)", "mode": "lines+markers"},
                                                                    {"x": x, "y": [s["snr"] for s in main], "name": "contrast SNR", "mode": "lines+markers", "yaxis": "y2"}], "exposure (ms)", "noise sigma (counts)", evs)
        exp.add_chart("sweep-saturation", "Saturated pixels vs exposure", [{"x": x, "y": [s["sat"] for s in main], "name": "% saturated", "mode": "lines+markers"}], "exposure (ms)", "% saturated pixels", evs)
        exp.add_chart("sweep-time", "Acquisition time vs exposure", [{"x": x, "y": [s["t"] for s in main], "name": "acquisition time (s)", "mode": "lines+markers"}], "exposure (ms)", "time (s, simulated)", evs)
        claims = []
        mono = all(main[i + 1]["mean"] >= main[i]["mean"] * 0.98 for i in range(len(main) - 1))
        claims.append(exp.add_claim(f"Mean image brightness {'increases monotonically' if mono else 'does not increase monotonically'} with exposure: {main[0]['mean']:.0f} counts at {main[0]['exposure_ms']:.0f} ms to {main[-1]['mean']:.0f} counts at {main[-1]['exposure_ms']:.0f} ms.",
                                    "measurement", [main[0]["ev"], main[-1]["ev"]]).claim_id)
        claims.append(exp.add_claim(f"Contrast SNR rises from {main[0]['snr']:.1f} to {max(s['snr'] for s in main):.1f} across the sweep (shot-noise limited regime); noise sigma {main[0]['sigma']:.1f} -> {main[-1]['sigma']:.1f} counts.",
                                    "measurement", [main[0]["ev"], main[-1]["ev"]]).claim_id)
        sat_first = next((s for s in main if s["sat"] > 0.1), None)
        if sat_first:
            claims.append(exp.add_claim(f"Saturation exceeds 0.1% of pixels from {sat_first['exposure_ms']:.0f} ms ({sat_first['sat']:.2f}%).", "measurement", [sat_first["ev"]]).claim_id)
        if ctrl:
            ratio = (ctrl["p99"] - 100) / max(main[0]["p99"] - 100, 1e-9)    # signal above the 100-count detector offset
            evc = exp.make_evidence(ctrl["image_id"], "none", {"first_image_id": main[0]["image_id"]}, "Drift control", round(ratio, 3), "signal ratio (repeat / first)", "repeat of first setting; p99 minus detector offset")
            claims.append(exp.add_claim(f"Drift control: repeating {main[0]['exposure_ms']:.0f} ms after the sweep gives 99th-percentile signal {ctrl['p99'] - 100:.0f} vs {main[0]['p99'] - 100:.0f} counts above offset "
                                        f"(ratio {ratio:.3f}). A ratio below 1 is consistent with cumulative photobleaching (simulated); later sweep frames are therefore slightly dimmer than an unbleached sample would be.",
                                        "measurement", [evc.evidence_id, main[0]["ev"]]).claim_id)
            self.data["drift_ratio"] = ratio
        exp.emit("analysis", "sweep_analyzed", f"Measured {len(shots)} frames; plotted brightness, noise/SNR, saturation and acquisition time vs exposure.", "success", evidence_ids=evs,
                 step_id=step.step_id, claim_ids=claims, details=self.details(inputs=[s["image_id"] for s in shots], tool="assess_image_quality", result={"rows": [{k: s[k] for k in ("image_id", "exposure_ms", "mean", "sigma", "snr", "sat", "t")} for s in shots]}))
        return f"{len(main)} settings analysed"

    async def h_recommend(self, step):
        if self.exp.adapter.get_instrument_state().get("modality") == "odmr":
            return await self.odmr_recommend(step)
        if self.exp.adapter.get_instrument_state().get("modality") == "sem":
            return await self.sem_recommend(step)
        exp = self.exp
        shots = [s for s in (self.data.get("shots") or self._skip("no sweep")) if not s["control"]]
        exp.set_agent("optimizer", "acting", "selecting setting")
        res = await tools.call(exp, "compare_experimental_results", image_ids=[s["image_id"] for s in shots], parameter="exposure_ms")
        rec = res["recommended"]
        await self.pace(0.5)
        if rec:
            ev = next(s["ev"] for s in shots if s["image_id"] == rec["image_id"])
            c = exp.add_claim(f"Recommended exposure: {rec['exposure_ms']:.0f} ms at the swept illumination. It is the smallest tested exposure with SNR >= {res['criteria']['snr_min']:.0f} "
                              f"and <= {res['criteria']['saturated_pct_max']}% saturated pixels (measured SNR {rec['snr']:.1f}, saturation {rec['saturated_pct']:.2f}%, dose {rec['dose']:.2f} %*s).",
                              "measurement", [ev], "optimizer", "qualitative: tested grid is discrete; true optimum may lie between tested values")
            msg = c.text
        else:
            c = exp.add_claim("No tested exposure satisfied both SNR and saturation limits; more illumination or a different range would need to be tested.", "hypothesis", [], "optimizer")
            msg = c.text
        exp.emit("optimizer", "recommendation", msg, "success" if rec else "warning", evidence_ids=[s["ev"] for s in shots if rec and s["image_id"] == rec["image_id"]],
                 step_id=step.step_id, claim_ids=[c.claim_id], details=self.details(tool="compare_experimental_results", result=res))
        return msg[:120]

    async def h_redirect_move(self, step):
        exp = self.exp
        st = exp.adapter.get_instrument_state()
        d, dist = step.args["direction"], step.args.get("distance_um", 150.0)
        dx, dy = {"left": (-dist, 0), "right": (dist, 0), "up": (0, -dist), "down": (0, dist)}[d]
        x = float(np.clip(st["stage_x_um"] + dx, LIMITS.stage_min_um, LIMITS.stage_max_um))
        y = float(np.clip(st["stage_y_um"] + dy, LIMITS.stage_min_um, LIMITS.stage_max_um))
        last = exp.store.records and list(exp.store.records)[-1]
        ev = exp.make_evidence(last, "arrow", {"x1": st["stage_x_um"], "y1": st["stage_y_um"], "x2": x, "y2": y}, f"Move {d}", round(math.hypot(x - st['stage_x_um'], y - st['stage_y_um']), 1),
                               "um", "researcher redirect", coordinate_system="stage_um", kind="prediction", agent="planner", style="target") if last else None
        p = await self.propose(step, "controller", "move_stage", {"x": round(x, 1), "y": round(y, 1)}, f"Researcher asked to investigate the {d} region instead.",
                               [ev.evidence_id] if ev else [], f"Prediction: field of view shifts {d}; no sample change.")
        await self.must(step, p, "Redirect move")
        return f"moved {d} to ({x:.0f}, {y:.0f})"
