import cv2
import numpy as np


def _hex_to_lab(hex_color: str) -> tuple[float, float]:
    cleaned = hex_color.strip().lstrip("#")
    valid_hex = len(cleaned) == 6 and all(
        c in "0123456789abcdefABCDEF" for c in cleaned
    )
    if not valid_hex:
        raise ValueError(f"Invalid hex color: {hex_color}")

    r = int(cleaned[0:2], 16)
    g = int(cleaned[2:4], 16)
    b = int(cleaned[4:6], 16)
    pixel = np.array([[[b, g, r]]], dtype=np.uint8)
    lab = cv2.cvtColor(pixel, cv2.COLOR_BGR2LAB)[0, 0]
    return float(lab[1]), float(lab[2])


def recolor_garment_lab(
    image_bytes: bytes,
    mask_bytes: bytes,
    target_hex: str,
) -> bytes:
    img = cv2.imdecode(np.frombuffer(image_bytes, np.uint8), cv2.IMREAD_COLOR)
    mask = cv2.imdecode(np.frombuffer(mask_bytes, np.uint8), cv2.IMREAD_GRAYSCALE)
    if img is None or mask is None:
        raise ValueError("Could not decode image or mask bytes.")

    if mask.shape[:2] != img.shape[:2]:
        mask = cv2.resize(mask, (img.shape[1], img.shape[0]), cv2.INTER_NEAREST)

    tgt_a, tgt_b = _hex_to_lab(target_hex)
    l_chan, a_chan, b_chan = cv2.split(cv2.cvtColor(img, cv2.COLOR_BGR2LAB))

    alpha = mask.astype(np.float32) / 255.0
    new_a = (a_chan * (1.0 - alpha) + tgt_a * alpha).astype(np.uint8)
    new_b = (b_chan * (1.0 - alpha) + tgt_b * alpha).astype(np.uint8)

    out_lab = cv2.merge([l_chan, new_a, new_b])
    out_bgr = cv2.cvtColor(out_lab, cv2.COLOR_LAB2BGR)

    ok, buf = cv2.imencode(".jpg", out_bgr, [cv2.IMWRITE_JPEG_QUALITY, 90])
    if not ok:
        raise ValueError("Failed to encode recolored image.")
    return buf.tobytes()