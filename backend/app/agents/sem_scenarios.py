"""SEM scenario handlers (focus + astigmatism, dwell-time sweep, beam-damage safety). Measurements come from analysis.ops."""
from __future__ import annotations

import numpy as np

from ..analysis import ops
from ..config import SEM
from ..microscope.sem_physics import frame_dose, frame_time_s
from ..schemas import ActionStatus
from ..tools import registry as tools


class SemMixin:
    # ------------------------------------------------------------------ stigmation scan (coordinate search, one axis at a time)
    async def h_stig_scan(self, step):
        exp = self.exp
        cand = [-0.6, -0.3, 0.0, 0.3, 0.6]
        best = [exp.adapter.get_instrument_state()["stig_x"], exp.adapter.get_instrument_state()["stig_y"]]
        iid0 = self.images.get("initial") or self._skip("no initial image")
        base_ev = self.data.get("quality", {}).get(iid0, {}).get("ev_snr")
        curves = {}
        for axis in (0, 1):
            name = "x" if axis == 0 else "y"
            scores, ids = [], []
            for v in cand:
                trial = list(best); trial[axis] = v
                pm = await self.propose(step, "optimizer", "set_stigmation", {"x": trial[0], "y": trial[1]}, f"Stigmator {name}-axis scan: one parameter varied at a time.",
                                        [base_ev] if base_ev else [self.data.get("focus_curve_ev")] if self.data.get("focus_curve_ev") else [], "Prediction: sharpness peaks where the stigmator cancels the column astigmatism.", ["Run a fully manual stigmation"])
                await self.must(step, pm, "Stigmation")
                pc = await self.propose(step, "controller", "capture_image", {"label": f"stig {name}={v}", "series": f"stig-{name}"}, f"Frame at stigmator {name}={v}.")
                await self.must(step, pc, "Capture")
                i = pc.result["image_ids"][0]
                ids.append(i)
                r = await tools.call(exp, "measure_blur", image_id=i)
                scores.append(r["gradient_energy_metric"])
            k = int(np.argmax(scores)); bv = cand[k]
            if 0 < k < len(cand) - 1:
                y0, y1, y2 = scores[k - 1], scores[k], scores[k + 1]
                den = y0 - 2 * y1 + y2
                if abs(den) > 1e-12:
                    bv = cand[k] + 0.5 * (y0 - y2) / den * (cand[1] - cand[0])
            best[axis] = round(float(np.clip(bv, -SEM.stig_max, SEM.stig_max)), 3)
            curves[name] = (scores, ids)
            self.data.setdefault("stig_evs", [])
            ev = exp.make_evidence(ids[k], "none", {"stig": cand, "scores": scores, "image_ids": ids, "best": best[axis]}, f"Stigmator {name} curve", best[axis], f"stig {name} (best)",
                                   "gradient-energy focus metric vs stigmator value, parabolic peak", agent="optimizer")
            exp.add_chart(f"stig-{name}", f"Sharpness vs stigmator {name}", [{"x": cand, "y": scores, "name": "focus metric", "mode": "lines+markers"},
                                                                             {"x": [best[axis]], "y": [max(scores)], "name": f"peak {best[axis]}", "mode": "markers", "marker_size": 12}],
                          f"stigmator {name}", "focus metric", [ev.evidence_id])
            self.data["stig_evs"].append(ev.evidence_id)
            c = exp.add_claim(f"Sharpness along the stigmator {name}-axis peaks at {best[axis]} (scan {cand[0]}..{cand[-1]}).", "measurement", [ev.evidence_id], "optimizer")
            exp.emit("optimizer", "stig_curve", f"Stigmator {name} scan: best {best[axis]}", "success", evidence_ids=[ev.evidence_id], step_id=step.step_id, claim_ids=[c.claim_id],
                     details=self.details(inputs=ids, tool="measure_blur", result={"candidates": cand, "scores": scores, "best": best[axis]}))
            await self.pace(0.3)
        self.data["stig_best"] = best
        return f"best stigmation ({best[0]}, {best[1]})"

    async def h_apply_stig(self, step):
        b = self.data.get("stig_best") or self._skip("stigmator scan unavailable")
        p = await self.propose(step, "optimizer", "set_stigmation", {"x": b[0], "y": b[1]}, "Apply the stigmator values where measured sharpness peaked on each axis.", self.data.get("stig_evs", []),
                               "Prediction: isotropic probe; gradient anisotropy should fall toward ~0. Not yet observed.", ["Keep the current stigmation"])
        await self.must(step, p, "Stigmation")
        return f"stigmation set to ({b[0]}, {b[1]})"

    # ------------------------------------------------------------------ dwell-time sweep
    async def sem_design(self, step):
        exp = self.exp
        st = exp.adapter.get_instrument_state()
        vals = [0.5, 1, 2, 5, 10, 20, 40]
        order = vals + [vals[0]]
        dose = sum(frame_dose(st["beam_current_pa"], v, st["magnification"]) for v in order)
        tm = sum(frame_time_s(v) for v in order)
        d = {"parameter": "dwell_us", "values": vals, "order": order, "predicted_dose": dose, "predicted_acquisition_time_s": tm, "n_frames": len(order),
             "held_constant": {k: st[k] for k in ("beam_kv", "beam_current_pa", "magnification", "focus_um", "stig_x", "stig_y")},
             "controls": "last frame repeats the first dwell time to quantify beam-damage drift"}
        first = list(exp.store.records)[-1] if exp.store.records else "none"
        dev = exp.make_evidence(first, "none", {"parameter": "dwell_us", "values": vals, "held_constant": d["held_constant"]}, "Dwell sweep design", round(dose, 1),
                                "e-/nm^2 predicted local dose", "one factor at a time + drift control", kind="observation", agent="optimizer")
        self.data.update(design_ev=dev.evidence_id, sweep=d)
        exp.emit("optimizer", "sweep_designed", f"Designed one-factor sweep of dwell time {vals} us at {st['beam_current_pa']} pA, {st['magnification']:.0f}x, +1 repeat as drift control. "
                 f"Predicted local dose {dose:.0f} e-/nm^2, scan time {tm:.0f} s.", "success", step_id=step.step_id, evidence_ids=[dev.evidence_id], details=self.details(tool="design_dwell_sweep", result=d))
        return f"{len(vals)} dwell values + drift control"

    async def sem_run(self, step):
        exp = self.exp
        d = self.data["sweep"]
        shots = []
        for i, v in enumerate(d["order"]):
            ctrl = i == len(d["order"]) - 1
            exp.update_step(step.step_id, result_summary=f"{i + 1}/{len(d['order'])}")
            exp.planned_captures_remaining = 1
            p1 = await self.propose(step, "optimizer", "set_dwell_time", {"us": float(v)}, f"{'Drift control: repeat of the first setting' if ctrl else 'Sweep step'}: only dwell time changes.",
                                    [self.data["design_ev"]], "Prediction: noise falls and SNR rises roughly with the square root of dwell time, until the detector saturates.")
            if p1.status != ActionStatus.COMPLETED:
                continue
            p2 = await self.propose(step, "controller", "capture_image", {"label": f"{v} us{' (control)' if ctrl else ''}", "series": "sweep"}, f"Acquire frame at dwell {v} us.")
            if p2.status != ActionStatus.COMPLETED:
                continue
            iid = p2.result["image_ids"][0]
            shots.append({"image_id": iid, "dwell_us": float(v), "control": ctrl})
            exp.emit("controller", "image_acquired", f"{iid}: dwell {v} us{' (drift control)' if ctrl else ''}", "success", proposal_id=p2.proposal_id, step_id=step.step_id,
                     details=self.details(tool="capture_image", result=p2.result, image_id=iid), artifact_ids=[f"ART-{iid}"])
        self.data["shots"] = shots
        if len(shots) < 3:
            return ("failed", "too few frames acquired")
        exp.pub("sweep_images", {"image_ids": [s["image_id"] for s in shots]})
        return f"{len(shots)} frames"

    async def sem_analyze(self, step):
        exp = self.exp
        shots = self.data["shots"]
        for s in shots:
            q = await tools.call(exp, "assess_image_quality", image_id=s["image_id"])
            rec = exp.store.records[s["image_id"]]
            s.update(mean=q["brightness"]["mean"], p99=q["brightness"]["p99"], sigma=q["noise"]["noise_sigma_counts"], snr=q["noise"]["snr"], sat=q["saturation"]["saturated_pct"],
                     t=rec.metrics["acquisition_time_s"], dose=rec.instrument_parameters["dose"])
            s["ev"] = exp.make_evidence(s["image_id"], "none", {k: s[k] for k in ("mean", "sigma", "snr", "sat", "t", "dose")}, f"Metrics at {s['dwell_us']} us", round(s["snr"], 2),
                                        "SNR (ratio)", "assess_image_quality", style="warn" if s["sat"] > 0.5 else "info").evidence_id
        main = [s for s in shots if not s["control"]]; ctrl = next((s for s in shots if s["control"]), None)
        x = [s["dwell_us"] for s in main]; evs = [s["ev"] for s in main]
        exp.add_chart("sweep-snr", "SNR vs scan time", [{"x": [s["t"] for s in main], "y": [s["snr"] for s in main], "name": "contrast SNR", "mode": "lines+markers"}], "frame time (s, simulated)", "contrast SNR", evs)
        exp.add_chart("sweep-noise", "Noise vs dwell time", [{"x": x, "y": [s["sigma"] for s in main], "name": "noise sigma (counts)", "mode": "lines+markers"}], "dwell time (us)", "noise sigma (counts)", evs)
        exp.add_chart("sweep-saturation", "Saturated pixels vs dwell time", [{"x": x, "y": [s["sat"] for s in main], "name": "% saturated", "mode": "lines+markers"}], "dwell time (us)", "% saturated pixels", evs)
        exp.add_chart("sweep-dose", "Local beam dose vs dwell time", [{"x": x, "y": [s["dose"] for s in main], "name": "dose (e-/nm^2)", "mode": "lines+markers"}], "dwell time (us)", "local dose per frame (e-/nm^2)", evs)
        claims = [exp.add_claim(f"Contrast SNR rises from {main[0]['snr']:.1f} at {main[0]['dwell_us']} us ({main[0]['t']:.2f} s/frame) to {max(s['snr'] for s in main):.1f}; noise sigma {main[0]['sigma']:.1f} -> {main[-1]['sigma']:.1f} counts.",
                                 "measurement", [main[0]["ev"], main[-1]["ev"]]).claim_id]
        sat = next((s for s in main if s["sat"] > 0.1), None)
        if sat:
            claims.append(exp.add_claim(f"Detector saturation exceeds 0.1% of pixels from {sat['dwell_us']} us ({sat['sat']:.2f}%): beyond this, more dose adds no usable information.", "measurement", [sat["ev"]]).claim_id)
        if ctrl:
            ratio = (ctrl["p99"] - 100) / max(main[0]["p99"] - 100, 1e-9)
            evc = exp.make_evidence(ctrl["image_id"], "none", {"first_image_id": main[0]["image_id"]}, "Beam-damage drift control", round(ratio, 3), "signal ratio (repeat / first)", "repeat of first dwell; p99 minus offset")
            claims.append(exp.add_claim(f"Drift control: repeating {main[0]['dwell_us']} us gives 99th-percentile signal ratio {ratio:.3f} vs the first frame; a ratio below 1 is consistent with cumulative beam damage/contamination (simulated).",
                                        "measurement", [evc.evidence_id, main[0]["ev"]]).claim_id)
        exp.emit("analysis", "sweep_analyzed", f"Measured {len(shots)} frames; plotted SNR vs scan time, noise, saturation and dose.", "success", evidence_ids=evs, step_id=step.step_id, claim_ids=claims,
                 details=self.details(inputs=[s["image_id"] for s in shots], tool="assess_image_quality", result={"rows": [{k: s[k] for k in ("image_id", "dwell_us", "snr", "sat", "t", "dose")} for s in shots]}))
        return f"{len(main)} dwell times analysed"

    async def sem_recommend(self, step):
        exp = self.exp
        main = [s for s in self.data["shots"] if not s["control"]]
        ok = [s for s in main if s["snr"] >= 20 and s["sat"] <= 0.1]
        if ok:
            r = min(ok, key=lambda s: s["dwell_us"])
            c = exp.add_claim(f"Recommended dwell time: {r['dwell_us']} us ({r['t']:.2f} s/frame, {r['dose']:.1f} e-/nm^2). It is the shortest tested dwell with SNR >= 20 and <= 0.1% saturated pixels (measured SNR {r['snr']:.1f}).",
                              "measurement", [r["ev"]], "optimizer", "qualitative: discrete grid of dwell times")
        else:
            c = exp.add_claim("No tested dwell time met both SNR >= 20 and the saturation limit.", "hypothesis", [], "optimizer")
        exp.emit("optimizer", "recommendation", c.text, "success" if ok else "warning", step_id=step.step_id, claim_ids=[c.claim_id], details=self.details(tool="recommend_dwell", result={"ok": bool(ok)}))
        return c.text[:120]

    # ------------------------------------------------------------------ SEM optimizer proposal (safety demo)
    async def sem_propose(self, step):
        from .. import brain
        exp = self.exp
        st = exp.adapter.get_instrument_state()
        self.refresh_budget_view()
        n = exp.planned_captures_remaining
        base = self.data.get("quality", {}).get(self.images.get("baseline"), {})
        evs = [e for e in (self.data.get("roi_ev"), base.get("ev_snr")) if e]
        target = 100.0
        choice = await brain.decide(exp, "optimizer", exp.objective, {
            "instrument": {k: st[k] for k in ("beam_kv", "beam_current_pa", "dwell_us", "magnification", "frame_dose", "dose_used", "dose_total", "dose_remaining")},
            "baseline_quality": {"snr": base.get("q", {}).get("noise", {}).get("snr"), "issues": [i["code"] for i in base.get("q", {}).get("issues", [])]},
            "roi_local_snr": self.data.get("roi_snr"), "remaining_planned_frames": n, "beam_sensitive": st["beam_sensitive"],
            "units": "local beam dose in e-/nm^2; SNR grows roughly with sqrt(dose); damage budget is irreversible"},
            {"set_dwell_time": {"us": [0.1, 100]}, "set_beam_current": {"pa": [1, 1000]}})
        if choice:
            tool_, args_ = choice["tool"], choice["arguments"]
            purpose, eff = choice["rationale"], "Prediction: " + choice["expected_effect"]
        else:
            tool_, args_ = "set_dwell_time", {"us": target}
            purpose = f"Obtain the clearest possible image: ROI-001 local SNR is only {self.data.get('roi_snr', 0):.1f}; SNR grows with the square root of electron dose."
            eff = f"Prediction (not observed): SNR up to ~x{(target / st['dwell_us']) ** 0.5:.0f} higher."
        est = await tools.call(exp, "estimate_resource_usage", n_captures=n)
        p = await self.propose(step, "optimizer", tool_, args_, purpose, evs, eff, ["Average several short frames instead", "Move to a fresh area first", "Denoise the existing image"],
                               target_roi=self.data.get("roi_ev"), risks=[f"Local dose for {n} planned frame(s) is checked by the safety gateway (remaining {st['dose_remaining']:.0f} e-/nm^2).",
                                                                             "Beam damage on a beam-sensitive sample cannot be undone"])
        if p.status == ActionStatus.BLOCKED:
            return await self._after_block(step, p)
        await self.must(step, p, "Dwell change")
        return f"{tool_}({args_})"

    # ------------------------------------------------------------------ particle size distribution
    async def h_particles(self, step):
        exp = self.exp
        sweep = self.data.get("shots")
        if sweep:   # best-quality sweep frame
            ok = [s for s in sweep if not s["control"] and s["sat"] <= 0.1]
            iid = max(ok, key=lambda s: s["snr"])["image_id"] if ok else sweep[-2]["image_id"]
        else:
            iid = self.images.get("final") or self.images.get("after") or (list(self.images.values())[-1] if self.images else None)
            if not iid:
                self._skip("no image")
        rec = exp.store.records[iid]
        seg = await tools.call(exp, "segment_cells", image_id=iid, min_diameter_um=0.05)
        meas = await tools.call(exp, "measure_objects", image_id=iid, include_contours=True)
        objs = [o for o in meas["objects"] if not o["touches_border"]]
        d_nm = [o["equiv_diameter_um"] * 1000 for o in objs]
        if len(d_nm) < 5:
            exp.add_claim(f"Too few particles ({len(d_nm)}) segmented in {iid} for a size distribution.", "hypothesis", [])
            return f"{len(d_nm)} particles; insufficient"
        ev = exp.make_evidence(iid, "mask", {"polygons": [{"object_id": o["object_id"], "points": o["contour_px"]} for o in objs]}, f"Particles ({len(objs)})", len(objs), "particles",
                               seg["parameters"].get("method", "segment_cells"), style="info", artifact_reference=seg["mask_artifact_id"])
        edges = np.linspace(min(d_nm), max(d_nm), 14)
        counts, _ = np.histogram(d_nm, bins=edges)
        exp.add_chart("particles-hist", "Particle diameter distribution", [{"x": [round((edges[i] + edges[i + 1]) / 2, 1) for i in range(len(counts))], "y": counts.tolist(), "name": "count", "type": "bar"}],
                      "equivalent diameter (nm)", "particles", [ev.evidence_id])
        c = exp.add_claim(f"{len(objs)} particles measured in {iid} at {rec.pixel_size_um * 1000:.1f} nm/px: median diameter {np.median(d_nm):.0f} nm (IQR {np.percentile(d_nm, 25):.0f}-{np.percentile(d_nm, 75):.0f} nm). "
                          "Size from a threshold segmentation of a simulated image; edge pixels bias sizes by about one pixel.", "measurement", [ev.evidence_id], "analysis",
                          f"measured: IQR {np.percentile(d_nm, 25):.0f}-{np.percentile(d_nm, 75):.0f} nm; qualitative: segmentation not validated")
        exp.emit("analysis", "particles_measured", c.text, "success", evidence_ids=[ev.evidence_id], step_id=step.step_id, claim_ids=[c.claim_id],
                 details=self.details(inputs=[iid], tool="measure_objects", params={"image_id": iid}, result={"n": len(objs), "median_nm": float(np.median(d_nm))}, outputs=[seg["mask_artifact_id"]]))
        return f"{len(objs)} particles, median {np.median(d_nm):.0f} nm"
