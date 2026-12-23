"""Pre-generate the synthetic sample (also happens automatically on first start). Usage: python scripts/generate_sample.py"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.microscope.sample import load_sample  # noqa: E402
img, truth, src = load_sample()
print(src, img.shape, f"{len(truth)} planted outliers (ground truth in data/sample_*_truth.json, used only by tests)")
