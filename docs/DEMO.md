# Hackathon demo (≈5 minutes)

Start: `./start.sh`, open http://localhost:8000. Mode: **Supervised autonomy** (default).

**1. Flagship — "Acquire the clearest possible image" (Scenario C)** — click *C · Clearest image*.
1. Planner drafts a 9-step plan; Controller acquires a baseline; Analysis shows low SNR and highlights **ROI-001** on the image.
2. Optimizer proposes **illumination 4% → 90%**. Right panel: action preview, evidence chips (click one to highlight it), a *prediction*, risks.
3. The deterministic gateway **BLOCKS** it (`R-DOSE-PLAN`): the budget bar shows projected dose beyond remaining minus reserve. The instrument is untouched.
   Try *Approve* — it is refused (hard constraint). You can **Reject**, **Request safer alternative**, or **Modify** the value.
4. The plan changes to **v2** (highlighted), the Optimizer proposes the Safety-recommended 38%; **approve** it (medium risk).
5. A new image is acquired; the before/after slider opens; the **Claims** tab shows the measured SNR change with a *measured* replicate uncertainty.
6. Audit log tab: the blocked proposal never reached `EXECUTING`.

**2. Natural-language intervention** — start Scenario C in *Manual approval* and type "Do not increase illumination." The planner
re-plans to use exposure; the gateway also enforces it independently.

**3. A / B / D** — blur → focus curve → before/after; investigation → candidates highlighted on image + minimap → 40× verification
(not a diagnosis); exposure sweep → 4 plots, click a point to open its frame, recommended exposure.

**Other controls**: Pause/Resume/Stop, mode selector, manual control (still gated), ROI tool (measures the raw array),
Denoise/CLAHE/Segment (new processed images, raw untouched), Report tab (Markdown export + run metrics).
Chat interventions to try: "Use a lower exposure." · "Investigate the region on the left instead." · "Skip segmentation and acquire another image." ·
"Stop the experiment and explain the findings so far."

Tip: `MICROPILOT_PACE=0.3 ./start.sh` speeds up the narration; `MICROPILOT_BLOCK_WAIT=60` gives more time to act on a block.
