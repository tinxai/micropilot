"""Optional: fetch a public microscopy image to use instead of the synthetic sample (needs network + scikit-image).
Usage: python scripts/download_sample.py  ->  data/public_sample.png ; then set MICROPILOT_SAMPLE_IMAGE=data/public_sample.png
(skimage.data.human_mitosis: HPA fluorescence nuclei image bundled with scikit-image's data registry.)"""
from pathlib import Path
import cv2
import numpy as np
from skimage import data
im = data.human_mitosis().astype(np.float32)
im = (im - im.min()) / (im.max() - im.min())
out = Path(__file__).resolve().parents[1] / "data" / "public_sample.png"
out.parent.mkdir(exist_ok=True)
cv2.imwrite(str(out), (im * 65535).astype(np.uint16))
print("wrote", out)
