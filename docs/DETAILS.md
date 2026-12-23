# MicroPilot — interpretable, human-in-the-loop multi-agent microscopy

> **Do not just automate scientific experiments. Make them observable, controllable, and verifiable.**

A working web platform in which a team of AI agents (Planner, Instrument Control, Data Analysis, Optimization,
Safety & Verification) operates a **virtual microscope** while the researcher watches the evidence, approves or blocks
actions, and redirects the experiment in natural language. It runs fully offline in **deterministic demo mode**
(no API key, no hardware).

## Quick start

```bash
./start.sh            # creates venv, installs deps, builds UI, serves http://localhost:8000
```
Requirements: Python 3.11+ (3.12 tested), Node 18+. `uv` is used if present, otherwise `pip`.

Dev mode: `cd backend && .venv/bin/python -m uvicorn app.main:create_app --factory --reload` and `cd frontend && npm run dev` (http://localhost:5173, proxies to :8000).

Tests: `cd backend && .venv/bin/python -m pytest -q` (60 tests, ~20 s).

LLM mode: copy `.env.example` to `.env` and set `OPENROUTER_API_KEY` (model via `MICROPILOT_MODEL`). With a key the agents are
genuinely LLM-driven at their decision points (`app/brain.py`): the **Optimizer** chooses illumination/exposure/gain (and recovers after a
safety block), the **Planner** composes plans for free-form requests from a validated vocabulary of safe steps, the **Safety Agent** adds an
advisory semantic review, and chat Q&A / report narration are grounded in stored claims. Each LLM choice is logged as an `llm_reasoning` event
(purple LLM badge in the Timeline). **The LLM never executes anything, never produces measurements, and cannot override the deterministic
gateway** — its proposals go through the same executor, and its review can only add caution (tested offline with a stubbed LLM).
Without a key everything runs in deterministic demo mode; scenario C then always shows the blocked 90% proposal, whereas the LLM Optimizer
may choose a safer action on its own.

## What you can do
Click a scenario (or type the sentence in the chat): **A** "Why does this image look blurry…", **B** "Scan this sample, identify unusual
cellular structures…", **C** "Acquire the clearest possible image…" (flagship), **D** "How does exposure time affect…".
See `DEMO.md` for a 5-minute script.

## Second instrument: simulated SEM (scanning electron microscope)
Switch **Instrument → Electron microscope (SEM)** in the top bar. Three scenarios: **E1** sharpen focus + correct astigmatism (Z-scan, then a
one-axis-at-a-time stigmator search), **E2** dwell-time vs noise sweep with particle-size measurement, **E3** clearest image of a *beam-sensitive* sample,
where an unsafe dwell time is blocked by the local beam-dose rule. The SEM has its own deterministic rules (`app/safety_sem.py`): voltage, current, dwell,
magnification and stigmator limits, an invalid voltage for beam-sensitive samples, and a **local** damage budget in e⁻/nm² (damage stays where the beam scanned).
**All SEM data are synthetic** (generated nanoparticles on a substrate); the physics (probe size, defocus, astigmatism, shot noise, damage) is simplified and
not validated against a real column. Real public SEM images were NOT used: the Mendeley Pd/C dataset (CC BY 4.0) could not be downloaded (its file server returned
an error), so no thresholds were calibrated on real micrographs. To try your own image: `MICROPILOT_SEM_IMAGE=/path/to/image.png`.

## Third instrument: simulated ODMR spectrometer (quantum sensing)
Switch **Instrument → Quantum sensing (ODMR)**. This matches the group's meeting direction (AI-driven acquisition with guardrails on a quantum-sensing /
ODMR testbed; laser power, spectrometer signal, real-time fitting). Scenarios: **Q1** survey sweep -> baseline correction -> zoom -> **weighted Lorentzian fit
with measured 1-sigma uncertainties** and a bias-field estimate cross-checked against the coarse survey; **Q2** one-factor laser-power sweep (contrast, linewidth,
SNR, a sensitivity figure of merit) with a recommendation; **Q3** an Optimizer proposal of 40 mW is **blocked** because the detector would exceed its 10 Mcps damage
threshold. Safety (`app/safety_odmr.py`): laser/microwave/frequency/point limits, detector count rate, laser+microwave heating combination, cumulative laser-energy
budget, timeout. Analysis (`app/analysis/odmr_ops.py`): baseline correction (raw spectrum stays untouched; a processed record is created), peak detection, fitting.
Tools `analyze_spectrum`, `detect_spectral_peaks`, `correct_spectral_baseline` are now real and exposed over MCP.
**The physics is an assumed, simplified NV-centre-ensemble model** (two dips at 2.87 GHz +/- 28 MHz/mT x B; power broadening; Poisson noise); the real testbed's
parameters, units and data format are unknown until Adrien's sample data arrives, so nothing here is calibrated to the real setup.

## Honest scope notes
* **The instrument and the sample are simulated.** The sample is a *procedurally generated* 4096×4096 fluorescence-like
  image (0.25 µm/px) with a few planted morphological outliers; it is not real biological data. Simulated effects (defocus blur,
  Poisson+read noise, saturation, limited FOV, parfocal offsets, local photobleaching) are **simplified, not physically validated**.
  The UI, API and reports label this everywhere. Dose budget/limits are simulator-specific (`backend/app/config.py`).
* **External simulators were not integrated.** Micro-Manager/Pycro-Manager need a Java Micro-Manager core, Lab Instrument MCP
  targets real lab hardware, pySTED is a STED-specific simulator, and the Virtual Teaching Microscope is a training resource.
  I did not install or inspect their APIs in this build; instead the `MicroscopeAdapter` interface (`app/microscope/base.py`)
  is the integration point (a Pycro-Manager adapter would implement the same 12 methods). Physical hardware control is disabled
  by default and no physical adapter ships.
* Spectroscopy / AFM tools (`analyze_spectrum`, `analyze_raman_spectrum`, …) are listed as **unavailable** (with reasons) and are
  not exposed over MCP; nothing is faked.
* Not implemented: the optional Phase-6 persistent skill memory, Cellpose integration, real-instrument adapters.
* Quality thresholds (e.g. sharpness vs in-focus reference per objective) are simulator-calibrated heuristics.
* No benchmark results are shipped. `GET /api/metrics` and the Report tab compute completion, unsafe-action prevention,
  quality improvement, interventions, latency, evidence coverage and resource use **from the current run only**.

## Layout
```
backend/app   FastAPI + agents + safety gateway + executor + virtual microscope + analysis + MCP
backend/tests 60 automated tests (safety, control, scenarios, provenance, MCP, WebSocket reconnect)
frontend/     React + TS + Vite + Tailwind v4 + shadcn-style UI + Plotly
docs/         ARCHITECTURE.md, DEMO.md
scripts/      download_sample.py (optional public image), generate_sample.py
```
