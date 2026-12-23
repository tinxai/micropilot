"""ODMR scenario handlers. All numbers come from analysis/odmr_ops (real fitting); the LLM (if any) only chooses actions."""
from __future__ import annotations

import numpy as np

from ..microscope import odmr_physics as P
from ..config import ODMR
from ..schemas import ActionStatus
from ..tools import registry as tools


def _f(x, nd=2):
    return f"{x:.{nd}f}" if isinstance(x, (int, float)) else str(x)


class OdmrMixin:
    # ------------------------------------------------------------------ assess a spectrum
    async def odmr_assess(self, step):
        exp = self.exp
        sid = self.img(step.args["key"])
        exp.set_agent("analysis", "acting", f"analysing {sid}")
        res = await tools.call(exp, "analyze_spectrum", spectrum_id=sid, fit=False)
        q = res["quality"]
        await self.pace(0.6)
        evs, claims = [], []
        for i, pk in enumerate(q["peaks"], 1):
            ev = exp.make_evidence(sid, "peak", {"x": pk["freq_ghz"], "label": f"dip {i}"}, f"Resonance dip {i}", round(pk["freq_ghz"], 4), "GHz", q["baseline"]["method"] + "; peak detection",
                                   coordinate_system="freq_ghz", style="info")
            evs.append(ev.evidence_id)
        ev_snr = exp.make_evidence(sid, "none", {}, "Dip SNR", round(q["snr"], 2), "SNR (ratio)", q["method"], style="warn" if q["snr"] < 5 else "ok")
        ev_c = exp.make_evidence(sid, "none", {}, "Dip depth (contrast)", round(q["contrast"] * 100, 2), "% (relative to baseline)", q["method"])
        evs += [ev_snr.evidence_id, ev_c.evidence_id]
        self.data.setdefault("quality", {})[sid] = {"q": q, "ev_snr": ev_snr.evidence_id, "peaks": evs[:len(q["peaks"])]}
        self.data["last_peaks"] = q["peaks"]
        self.data["last_peak_evs"] = evs[:len(q["peaks"])]
        if q["peaks"]:
            txt = ", ".join(f"{p['freq_ghz']:.3f}" for p in q["peaks"])
            claims.append(exp.add_claim(f"{sid} shows {q['n_peaks']} resonance dip(s) at {txt} GHz (depth {q['contrast'] * 100:.1f}%, dip SNR {q['snr']:.1f}).", "measurement", evs).claim_id)
            if q["n_peaks"] == 2:
                claims.append(exp.add_claim("Two dips placed symmetrically about 2.87 GHz suggest a bias magnetic field along an NV axis. A hypothesis until the splitting is fitted.", "hypothesis", evs[:2]).claim_id)
        if any(i["code"] == "low_snr" for i in q["issues"]):
            claims.append(exp.add_claim(f"{sid} has low dip SNR ({q['snr']:.1f} < 5): fit parameters from this spectrum would carry large uncertainties.", "measurement", [ev_snr.evidence_id]).claim_id)
        if not q["peaks"]:
            claims.append(exp.add_claim(f"No resonance dip was detected in {sid}.", "measurement", [ev_snr.evidence_id]).claim_id)
        exp.emit("analysis", "quality_assessed", f"{sid}: {q['n_peaks']} dip(s), depth {q['contrast'] * 100:.1f}%, SNR {q['snr']:.1f}" + (" -> " + ", ".join(i["code"] for i in q["issues"]) if q["issues"] else ""),
                 "warning" if q["issues"] else "success", evidence_ids=evs, step_id=step.step_id, claim_ids=claims,
                 details=self.details(inputs=[sid], tool="analyze_spectrum", params={"spectrum_id": sid, "fit": False}, result={"peaks": q["peaks"], "snr": q["snr"], "issues": q["issues"], "method": q["method"]}))
        return f"{sid}: {q['n_peaks']} dips, SNR {q['snr']:.1f}"

    async def h_baseline(self, step):
        exp = self.exp
        sid = self.img(step.args["key"])
        r = await tools.call(exp, "correct_spectral_baseline", spectrum_id=sid)
        await self.pace(0.4)
        new = r["output_spectrum_id"]
        ev = exp.make_evidence(new, "none", {"parent": sid, **r["parameters"]}, "Baseline correction", r["parameters"]["n_points_used"], "off-resonance points used", r["parameters"]["method"], kind="observation")
        exp.emit("analysis", "baseline_corrected", f"{sid} -> {new}: {r['parameters']['method']}", "success", evidence_ids=[ev.evidence_id], step_id=step.step_id,
                 details=self.details(inputs=[sid], tool="correct_spectral_baseline", params={"spectrum_id": sid}, result=r, outputs=[r["artifact_id"]]), artifact_ids=[r["artifact_id"]])
        self.data["baseline_spec"] = new
        return f"{new} (raw {sid} untouched)"

    # ------------------------------------------------------------------ zoom the sweep onto the dips
    async def h_zoom_sweep(self, step):
        exp = self.exp
        pk = self.data.get("last_peaks") or self._skip("no dips detected to zoom on")
        evs = self.data.get("last_peak_evs", [])
        fs = [p["freq_ghz"] for p in pk]
        lo, hi = round(min(fs) - 0.05, 3), round(max(fs) + 0.05, 3)
        for tool_, args_, why in (("set_freq_range", {"start": lo, "stop": hi}, f"Zoom onto the detected dips ({lo}-{hi} GHz): finer frequency resolution, one parameter at a time."),
                                  ("set_n_points", {"n": 361}, "More points across the narrower range to resolve the ~5 MHz linewidth."),
                                  ("set_averages", {"n": 20}, "Average more sweeps to raise the dip SNR (no extra laser power).")):
            p = await self.propose(step, "optimizer", tool_, args_, why, evs, "Prediction: dips are resolved with several points across each linewidth; SNR rises with the square root of averages.",
                                   ["Keep the coarse sweep and fit it"])
            await self.must(step, p, tool_)
        return f"sweep {lo}-{hi} GHz, 361 points, 20 averages"

    # ------------------------------------------------------------------ fit
    async def h_fit_resonance(self, step):
        exp = self.exp
        sid = self.images.get("zoom") or self._skip("no zoomed spectrum")
        exp.set_agent("analysis", "acting", f"fitting {sid}")
        res = await tools.call(exp, "analyze_spectrum", spectrum_id=sid, fit=True)
        await self.pace(0.6)
        fit = res.get("fit") or {}
        if not fit.get("ok"):
            exp.add_claim(f"The Lorentzian fit of {sid} did not converge ({fit.get('reason')}).", "hypothesis", [])
            return ("failed", f"fit failed: {fit.get('reason')}")
        f, y = exp.store.get(sid)[0], exp.store.get(sid)[1]
        evs, claims = [], []
        for i, c in enumerate(fit["components"], 1):
            ev = exp.make_evidence(sid, "band", {"x0": c["center_ghz"] - c["fwhm_mhz"] / 2000, "x1": c["center_ghz"] + c["fwhm_mhz"] / 2000, "center": c["center_ghz"], "label": f"dip {i}"},
                                   f"Fit dip {i}: {c['center_ghz']:.4f} GHz, FWHM {c['fwhm_mhz']:.1f} MHz", {"center_ghz": c["center_ghz"], "center_err_ghz": c["center_err_ghz"], "fwhm_mhz": c["fwhm_mhz"],
                                   "fwhm_err_mhz": c["fwhm_err_mhz"], "contrast": c["contrast"], "contrast_err": c["contrast_err"]}, None, fit["method"], coordinate_system="freq_ghz", style="ok")
            evs.append(ev.evidence_id)
        ev_curve = exp.make_evidence(sid, "line", {"x": [round(float(v), 5) for v in f], "y": [round(float(v), 2) for v in fit["model"]], "label": "fit"}, "Lorentzian fit curve",
                                     round(fit["reduced_chi2"], 3), "reduced chi-squared", fit["method"], coordinate_system="freq_ghz", style="ok")
        evs.append(ev_curve.evidence_id)
        chi = fit["reduced_chi2"]
        if "b_mt" in fit:
            ev_b = exp.make_evidence(sid, "none", {"splitting_mhz": fit["splitting_mhz"], "splitting_err_mhz": fit["splitting_err_mhz"]}, "Bias field from dip splitting", round(fit["b_mt"], 4), "mT",
                                     "B = splitting / (2 x 28 MHz/mT)", coordinate_system="freq_ghz")
            evs.append(ev_b.evidence_id)
            # independent cross-check from the coarse survey (different spectrum, ~2.5 MHz grid)
            sv = self.images.get("survey")
            survey_b = None
            cross = []
            if sv and self.data.get("quality", {}).get(sv, {}).get("q", {}).get("n_peaks") == 2:
                pk = self.data["quality"][sv]["q"]["peaks"]
                survey_b = (pk[1]["freq_ghz"] - pk[0]["freq_ghz"]) * 1000 / (2 * P.GAMMA_MHZ_PER_MT)
                step_mhz = abs(exp.store.get(sv)[0][1] - exp.store.get(sv)[0][0]) * 1000
                survey_err = step_mhz / np.sqrt(6) / (2 * P.GAMMA_MHZ_PER_MT) * 2          # ~uniform quantisation error on two dip positions
                cross = self.data["quality"][sv]["peaks"]
            good = chi < 1.8
            consistent = survey_b is not None and abs(survey_b - fit["b_mt"]) < 3 * float(np.hypot(survey_err, fit["b_err_mt"])) if survey_b is not None else False
            text = (f"Bias field B = {fit['b_mt']:.4f} +/- {fit['b_err_mt']:.4f} mT (1 sigma) from a dip splitting of {fit['splitting_mhz']:.2f} +/- {fit['splitting_err_mhz']:.2f} MHz; "
                    f"fit reduced chi-squared {chi:.2f}.")
            if survey_b is not None:
                text += f" Independent coarse-survey estimate: {survey_b:.2f} mT ({'consistent' if consistent else 'NOT consistent'} within 3 sigma)."
            unc = f"measured: 1-sigma fit error {fit['b_err_mt']:.4f} mT (covariance of a weighted Lorentzian fit); reduced chi2 {chi:.2f}"
            kind = "confirmed_finding" if (good and consistent) else "measurement"
            claims.append(exp.add_claim(text, kind, evs + cross, "analysis", unc).claim_id)
            if not good:
                claims.append(exp.add_claim(f"Fit quality is poor (reduced chi-squared {chi:.2f} > 1.8): treat the quoted uncertainties as unreliable.", "measurement", [ev_curve.evidence_id]).claim_id)
            for i, c in enumerate(fit["components"], 1):
                claims.append(exp.add_claim(f"Dip {i}: centre {c['center_ghz']:.4f} +/- {c['center_err_ghz']:.4f} GHz, FWHM {c['fwhm_mhz']:.2f} +/- {c['fwhm_err_mhz']:.2f} MHz, contrast {c['contrast'] * 100:.2f} +/- {c['contrast_err'] * 100:.2f}%.",
                                            "measurement", [evs[i - 1]], "analysis", "measured: 1-sigma errors from the fit covariance").claim_id)
        exp.set_agent("analysis", "idle", "")
        exp.emit("analysis", "resonance_fit", f"Fit of {sid}: B = {fit.get('b_mt', float('nan')):.4f} +/- {fit.get('b_err_mt', float('nan')):.4f} mT, reduced chi2 {chi:.2f}", "success" if chi < 1.8 else "warning",
                 evidence_ids=evs, step_id=step.step_id, claim_ids=claims, details=self.details(inputs=[sid], tool="analyze_spectrum", params={"spectrum_id": sid, "fit": True}, result={k: v for k, v in fit.items() if k != "model"}))
        self.data["fit"] = fit
        return f"B = {fit.get('b_mt', 0):.4f} +/- {fit.get('b_err_mt', 0):.4f} mT (chi2 {chi:.2f})"

    # ------------------------------------------------------------------ before/after comparison
    async def odmr_compare(self, step):
        exp = self.exp
        a, b = self.img(step.args["a"]), self.img(step.args["b"])
        ra = await tools.call(exp, "analyze_spectrum", spectrum_id=a, fit=False)
        rb = await tools.call(exp, "analyze_spectrum", spectrum_id=b, fit=False)
        qa, qb = ra["quality"], rb["quality"]
        pa, pb = exp.store.records[a].instrument_parameters, exp.store.records[b].instrument_parameters
        changed = [f"{k}: {pa[k]} -> {pb[k]}" for k in pb if k != "dose" and pa.get(k) != pb.get(k)]
        eva = exp.make_evidence(a, "none", {}, f"Before ({a}) dip SNR", round(qa["snr"], 2), "SNR (ratio)", qa["method"])
        evb = exp.make_evidence(b, "none", {}, f"After ({b}) dip SNR", round(qb["snr"], 2), "SNR (ratio)", qb["method"])
        ev_cmp = exp.make_evidence(b, "none", {"before_image_id": a, "after_image_id": b}, "Before/after comparison", {"snr_before": qa["snr"], "snr_after": qb["snr"], "peaks_before": qa["n_peaks"], "peaks_after": qb["n_peaks"]},
                                   None, "analyze_spectrum before/after", kind="observation")
        evs = [eva.evidence_id, evb.evidence_id, ev_cmp.evidence_id]
        unc = None
        if "replicate" in self.images and exp.scenario == "odmr_safe":
            rr = await tools.call(exp, "analyze_spectrum", spectrum_id=self.images["replicate"], fit=False)
            d = abs(rr["quality"]["snr"] - qb["snr"])
            unc = f"measured: dip SNR differs by {d:.2f} between two identical acquisitions ({b} vs {self.images['replicate']})"
            evr = exp.make_evidence(self.images["replicate"], "none", {"first": b}, "Replicate repeatability", round(d, 3), "SNR difference", "analyze_spectrum (identical settings)")
            evs.append(evr.evidence_id)
        improved = qb["snr"] > qa["snr"] * 1.3
        text = f"Settings changed ({'; '.join(changed) or 'none'}): dip SNR {qa['snr']:.1f} -> {qb['snr']:.1f}; dips detected {qa['n_peaks']} -> {qb['n_peaks']}; dip depth {qa['contrast'] * 100:.1f}% -> {qb['contrast'] * 100:.1f}%."
        c = exp.add_claim(text, "confirmed_finding" if improved else "measurement", evs, "analysis", unc)
        exp.emit("analysis", "comparison", text, "success", evidence_ids=evs, step_id=step.step_id, claim_ids=[c.claim_id],
                 details=self.details(inputs=[a, b], tool="analyze_spectrum", result={"before": {"snr": qa["snr"], "peaks": qa["peaks"]}, "after": {"snr": qb["snr"], "peaks": qb["peaks"]}}, parameter_changes=changed))
        exp.pub("focus_compare", {"before": a, "after": b})
        await self.pace()
        return f"{a} -> {b}: SNR {qa['snr']:.1f} -> {qb['snr']:.1f}"

    # ------------------------------------------------------------------ optimizer proposal (detector-safety demo)
    async def odmr_propose(self, step):
        from .. import brain
        exp = self.exp
        st = exp.adapter.get_instrument_state()
        self.refresh_budget_view()
        n = exp.planned_captures_remaining
        base = self.data.get("quality", {}).get(self.images.get("baseline"), {})
        evs = [base["ev_snr"]] if base.get("ev_snr") else []
        target = 40.0
        choice = await brain.decide(exp, "optimizer", exp.objective, {
            "instrument": {k: st[k] for k in ("laser_mw", "mw_dbm", "dwell_ms", "n_avg", "n_points", "count_rate_mcps", "detector_max_mcps", "dose_remaining", "dose_total", "acq_time_s")},
            "baseline": {"dip_snr": base.get("q", {}).get("snr"), "issues": [i["code"] for i in base.get("q", {}).get("issues", [])]}, "remaining_planned_acquisitions": n,
            "units": "laser energy in mJ; count rate in Mcps (the detector is damaged above detector_max_mcps)"},
            {"set_laser_power": {"mw": [0, 50]}, "set_averages": {"n": [1, 1000]}, "set_point_dwell": {"ms": [0.05, 500]}})
        if choice:
            tool_, args_, purpose, eff = choice["tool"], choice["arguments"], choice["rationale"], "Prediction: " + choice["expected_effect"]
            if tool_ in ("set_averages",):
                args_ = {"n": int(args_["n"])}
        else:
            tool_, args_ = "set_laser_power", {"mw": target}
            purpose = f"Obtain the clearest spectrum: dip SNR is only {base.get('q', {}).get('snr', 0):.1f}; photon counts, and so SNR, grow with laser power."
            eff = f"Prediction (not observed): detected photon rate up to ~x{target / st['laser_mw']:.0f}; dip SNR rises roughly with its square root."
        p = await self.propose(step, "optimizer", tool_, args_, purpose, evs, eff, ["Average more sweeps instead", "Lengthen the per-point dwell", "Narrow the sweep around the known dips"],
                               risks=[f"Photon rate would reach about {P.count_rate_mcps(args_.get('mw', st['laser_mw'])):.1f} Mcps; the detector is damaged above {ODMR.detector_max_mcps} Mcps.", "Laser energy cannot be un-delivered"])
        if p.status == ActionStatus.BLOCKED:
            return await self._after_block(step, p)
        await self.must(step, p, "Signal change")
        return f"{tool_}({args_})"

    # ------------------------------------------------------------------ laser-power sweep
    async def odmr_design(self, step):
        exp = self.exp
        st = exp.adapter.get_instrument_state()
        vals = [1.0, 2.0, 4.0, 8.0, 12.0, 16.0, 19.0]
        order = vals + [vals[0]]
        e = sum(P.energy_mj(v, st["n_points"], st["dwell_ms"], st["n_avg"]) for v in order)
        d = {"parameter": "laser_mw", "values": vals, "order": order, "predicted_dose": e, "predicted_acquisition_time_s": st["acq_time_s"] * len(order), "n_frames": len(order),
             "held_constant": {k: st[k] for k in ("mw_dbm", "f_start_ghz", "f_stop_ghz", "n_points", "dwell_ms", "n_avg")}, "controls": "last spectrum repeats the first setting to measure repeatability"}
        first = list(exp.store.records)[-1] if exp.store.records else "none"
        dev = exp.make_evidence(first, "none", {"parameter": "laser_mw", "values": vals, "held_constant": d["held_constant"]}, "Laser sweep design", round(e, 1), "mJ predicted laser energy", "one factor at a time + repeat control",
                                kind="observation", agent="optimizer")
        self.data.update(design_ev=dev.evidence_id, sweep=d)
        exp.emit("optimizer", "sweep_designed", f"Designed one-factor sweep of laser power {vals} mW (all below the detector threshold: max {P.count_rate_mcps(max(vals)):.1f} Mcps), "
                 f"+1 repeat. Predicted laser energy {e:.0f} mJ, time {d['predicted_acquisition_time_s']:.0f} s.", "success", step_id=step.step_id, evidence_ids=[dev.evidence_id], details=self.details(tool="design_laser_sweep", result=d))
        return f"{len(vals)} laser powers + repeat control"

    async def odmr_run(self, step):
        exp = self.exp
        d = self.data["sweep"]
        shots = []
        for i, v in enumerate(d["order"]):
            ctrl = i == len(d["order"]) - 1
            exp.update_step(step.step_id, result_summary=f"{i + 1}/{len(d['order'])}")
            exp.planned_captures_remaining = 1
            p1 = await self.propose(step, "optimizer", "set_laser_power", {"mw": float(v)}, f"{'Repeat of the first setting (repeatability)' if ctrl else 'Sweep step'}: only laser power changes.",
                                    [self.data["design_ev"]], "Prediction: photon rate rises ~linearly; contrast falls and lines broaden at higher laser power.")
            if p1.status != ActionStatus.COMPLETED:
                continue
            p2 = await self.propose(step, "controller", "acquire_spectrum", {"label": f"{v} mW{' (repeat)' if ctrl else ''}", "series": "sweep"}, f"Acquire spectrum at {v} mW.")
            if p2.status != ActionStatus.COMPLETED:
                continue
            sid = p2.result["image_ids"][0]
            shots.append({"image_id": sid, "laser_mw": float(v), "control": ctrl})
            exp.emit("controller", "image_acquired", f"{sid}: spectrum at {v} mW{' (repeat)' if ctrl else ''}", "success", proposal_id=p2.proposal_id, step_id=step.step_id,
                     details=self.details(tool="acquire_spectrum", result=p2.result, image_id=sid), artifact_ids=[f"ART-{sid}"])
        self.data["shots"] = shots
        if len(shots) < 4:
            return ("failed", "too few spectra acquired")
        exp.pub("sweep_images", {"image_ids": [s["image_id"] for s in shots]})
        return f"{len(shots)} spectra"

    async def odmr_analyze(self, step):
        exp = self.exp
        shots = self.data["shots"]
        exp.set_agent("analysis", "acting", "fitting all spectra")
        for s in shots:
            r = await tools.call(exp, "analyze_spectrum", spectrum_id=s["image_id"], fit=True)
            q, fit = r["quality"], r.get("fit") or {}
            ok = bool(fit.get("ok") and len(fit.get("components", [])) == 2 and fit["reduced_chi2"] < 2.5)
            comps = fit.get("components", [])
            rate = P.count_rate_mcps(s["laser_mw"])
            s.update(snr=q["snr"], ok=ok, rate=rate, energy=exp.store.records[s["image_id"]].instrument_parameters["dose"])
            if ok:
                s["contrast"] = float(np.mean([c["contrast"] for c in comps])); s["fwhm"] = float(np.mean([c["fwhm_mhz"] for c in comps]))
                s["fwhm_err"] = float(np.mean([c["fwhm_err_mhz"] for c in comps])); s["fom"] = s["fwhm"] / (s["contrast"] * np.sqrt(rate)); s["chi2"] = fit["reduced_chi2"]
            s["ev"] = exp.make_evidence(s["image_id"], "none", {k: s.get(k) for k in ("snr", "contrast", "fwhm", "fom", "rate", "energy")}, f"Fit at {s['laser_mw']} mW", round(s["fom"], 2) if ok else None,
                                        "sensitivity figure of merit (lower is better)" if ok else None, "weighted Lorentzian fit per spectrum", style="ok" if ok else "warn").evidence_id
            await self.pace(0.1)
        main = [s for s in shots if not s["control"]]; good = [s for s in main if s["ok"]]; ctrl = next((s for s in shots if s["control"]), None)
        x = [s["laser_mw"] for s in good]; evs = [s["ev"] for s in main]
        exp.add_chart("sweep-contrast", "Contrast and linewidth vs laser power", [{"x": x, "y": [s["contrast"] * 100 for s in good], "name": "contrast (%)", "mode": "lines+markers"},
                                                                                 {"x": x, "y": [s["fwhm"] for s in good], "name": "linewidth FWHM (MHz)", "mode": "lines+markers", "yaxis": "y2"}], "laser power (mW)", "contrast (%)", evs)
        exp.add_chart("sweep-snr", "Dip SNR vs laser power", [{"x": [s["laser_mw"] for s in main], "y": [s["snr"] for s in main], "name": "dip SNR", "mode": "lines+markers"}], "laser power (mW)", "dip SNR", evs)
        exp.add_chart("sweep-fom", "Sensitivity figure of merit vs laser power", [{"x": x, "y": [s["fom"] for s in good], "name": "linewidth / (contrast x sqrt(rate))", "mode": "lines+markers"}], "laser power (mW)", "figure of merit (lower = better)", evs)
        exp.add_chart("sweep-energy", "Laser energy per spectrum vs laser power", [{"x": [s["laser_mw"] for s in main], "y": [s["energy"] for s in main], "name": "mJ", "mode": "lines+markers"}], "laser power (mW)", "laser energy (mJ)", evs)
        claims = []
        if len(good) >= 3:
            claims.append(exp.add_claim(f"Contrast falls from {good[0]['contrast'] * 100:.1f}% at {good[0]['laser_mw']} mW to {good[-1]['contrast'] * 100:.1f}% at {good[-1]['laser_mw']} mW while the linewidth broadens from "
                                        f"{good[0]['fwhm']:.1f} to {good[-1]['fwhm']:.1f} MHz (power broadening, simulated).", "measurement", [good[0]["ev"], good[-1]["ev"]], "analysis", "measured: 1-sigma fit errors per spectrum").claim_id)
        if ctrl and main and main[0]["ok"] and ctrl["ok"]:
            diff = abs(ctrl["fwhm"] - main[0]["fwhm"])
            evc = exp.make_evidence(ctrl["image_id"], "none", {"first": main[0]["image_id"]}, "Repeatability", round(diff, 3), "MHz linewidth difference", "repeat of first setting")
            claims.append(exp.add_claim(f"Repeatability: repeating {main[0]['laser_mw']} mW changes the fitted linewidth by {diff:.2f} MHz (fit error {main[0]['fwhm_err']:.2f} MHz).", "measurement", [evc.evidence_id, main[0]["ev"]], "analysis",
                                        f"measured: repeat difference {diff:.2f} MHz").claim_id)
        n_bad = len(main) - len(good)
        if n_bad:
            claims.append(exp.add_claim(f"{n_bad} spectrum/spectra were too noisy to fit reliably (reduced chi-squared >= 2.5 or no two dips) and are excluded from the figure of merit.", "measurement", [s["ev"] for s in main if not s["ok"]]).claim_id)
        exp.emit("analysis", "sweep_analyzed", f"Fitted {len(good)}/{len(main)} spectra; plotted contrast, linewidth, SNR, figure of merit and laser energy vs laser power.", "success", evidence_ids=evs, step_id=step.step_id, claim_ids=claims,
                 details=self.details(inputs=[s["image_id"] for s in shots], tool="analyze_spectrum", result={"rows": [{k: s.get(k) for k in ("image_id", "laser_mw", "snr", "contrast", "fwhm", "fom", "ok")} for s in shots]}))
        return f"{len(good)}/{len(main)} spectra fitted"

    async def odmr_recommend(self, step):
        exp = self.exp
        good = [s for s in self.data["shots"] if not s["control"] and s["ok"]]
        cand = [s for s in good if s["rate"] <= 0.8 * ODMR.detector_max_mcps]
        if cand:
            r = min(cand, key=lambda s: s["fom"])
            c = exp.add_claim(f"Recommended laser power: {r['laser_mw']} mW (figure of merit {r['fom']:.1f}, contrast {r['contrast'] * 100:.1f}%, linewidth {r['fwhm']:.1f} MHz, {r['rate']:.1f} Mcps = {r['rate'] / ODMR.detector_max_mcps:.0%} of the detector threshold, "
                              f"{r['energy']:.0f} mJ per spectrum). It minimises linewidth / (contrast x sqrt(count rate)) among tested powers within 80% of the detector limit.", "measurement", [r["ev"]], "optimizer",
                              "qualitative: discrete power grid; the figure of merit is a simplified proxy for magnetic sensitivity")
        else:
            c = exp.add_claim("No tested laser power gave a reliable fit within the detector limit.", "hypothesis", [], "optimizer")
        exp.emit("optimizer", "recommendation", c.text, "success" if cand else "warning", step_id=step.step_id, claim_ids=[c.claim_id], details=self.details(tool="recommend_laser", result={"ok": bool(cand)}))
        return c.text[:120]
