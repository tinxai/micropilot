# MicroPilot

Interpretable, human-in-the-loop multi-agent microscopy. AI agents plan and run experiments on a **virtual instrument** while you watch the evidence, approve or block actions, and redirect them in plain English.

> All instruments and data are **simulated**. Nothing here is physically validated.

![A safety block: the proposed 90% illumination is rejected](docs/images/safety-block.jpg)

## Features

- Planner, Instrument Control, Data Analysis, Optimization and Safety agents
- Deterministic safety gateway that the LLM cannot override
- Claims linked to the evidence behind them
- Three simulated instruments: fluorescence microscope, SEM, ODMR spectrometer
- Runs offline with no API key

| Before / after comparison | Evidence-linked claims |
|---|---|
| ![Comparison](docs/images/comparison.jpg) | ![Claims](docs/images/claims.jpg) |

## Quick start

Needs Python 3.11+ and Node 18+.

```bash
./start.sh   # then open http://localhost:8000
```

To use an LLM, copy `.env.example` to `.env` and set `OPENROUTER_API_KEY`.

## Tests

```bash
cd backend && .venv/bin/python -m pytest -q
```

## More

[Details and limitations](docs/DETAILS.md) · [Architecture](docs/ARCHITECTURE.md) · [Demo script](docs/DEMO.md)
