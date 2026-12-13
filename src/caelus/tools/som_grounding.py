"""Hybrid UIA + OCR Set-of-Mark (SoM) visual grounding and before/after visual diff."""

from __future__ import annotations

import base64
import io
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple


@dataclass(frozen=True)
class SomAnnotationResult:
    """Annotated PNG + compact mark coordinate map."""

    image_base64: str
    image_data_url: str
    width: int
    height: int
    marks: Dict[int, Dict[str, Any]]

    def to_tool_payload(self) -> Dict[str, Any]:
        return {
            "_multimodal_image_url": self.image_data_url,
            "width": self.width,
            "height": self.height,
            "mark_count": len(self.marks),
            "marks": {str(k): v for k, v in self.marks.items()},
        }


def verify_visual_change(
    before_png: bytes,
    after_png: bytes,
    *,
    threshold: float = 0.005,
) -> Dict[str, Any]:
    """Compares two transient PNG frames and reports whether the visual state changed."""
    from PIL import Image, ImageChops

    img_a = Image.open(io.BytesIO(before_png)).convert("RGB")
    img_b = Image.open(io.BytesIO(after_png)).convert("RGB")
    if img_b.size != img_a.size:
        img_b = img_b.resize(img_a.size)

    diff = ImageChops.difference(img_a, img_b)
    # Downsample to bounded thumbnail for <5ms comparison on 1080p/4K frames
    thumb = diff.resize((160, 90))
    pixels = list(getattr(thumb, "get_flattened_data", thumb.getdata)())
    changed_pixels = sum(1 for r, g, b in pixels if (r + g + b) > 24)
    ratio = changed_pixels / max(1, len(pixels))
    return {
        "changed": ratio >= float(threshold),
        "changed_ratio": round(ratio, 4),
        "threshold": float(threshold),
    }


class SomGroundingEngine:
    """Draws numbered Set-of-Mark overlays onto screenshots and caches ephemeral mark coordinates."""

    def __init__(self) -> None:
        self._latest_marks: Dict[int, Dict[str, Any]] = {}

    def clear_marks(self) -> None:
        self._latest_marks.clear()

    def resolve_mark(self, mark_id: int) -> Dict[str, Any]:
        mid = int(mark_id)
        if mid not in self._latest_marks:
            raise ValueError(f"Unknown or expired SoM mark_id={mid}. Run screen_som_annotate first.")
        return dict(self._latest_marks[mid])

    def annotate(
        self,
        png_bytes: bytes,
        *,
        uia_elements: Optional[List[Dict[str, Any]]] = None,
        ocr_boxes: Optional[List[Dict[str, Any]]] = None,
        max_marks: int = 40,
        origin_x: int = 0,
        origin_y: int = 0,
    ) -> SomAnnotationResult:
        from PIL import Image, ImageDraw, ImageFont

        img = Image.open(io.BytesIO(png_bytes)).convert("RGBA")
        w, h = img.size
        draw = ImageDraw.Draw(img)
        font = ImageFont.load_default()

        candidates: List[Tuple[int, int, int, int, str, str]] = []
        for el in uia_elements or []:
            rect = el.get("rect") or el.get("bbox")
            if isinstance(rect, (list, tuple)) and len(rect) == 4:
                l, t, r, b = [int(v) for v in rect]
            elif all(k in el for k in ("left", "top", "width", "height")):
                l = int(el["left"])
                t = int(el["top"])
                r = l + int(el["width"])
                b = t + int(el["height"])
            else:
                continue
            label = str(el.get("name") or el.get("control_type") or "uia").strip()[:40]
            candidates.append((l, t, r, b, label, "uia"))

        for box in ocr_boxes or []:
            if all(k in box for k in ("left", "top", "width", "height")):
                l = int(box["left"])
                t = int(box["top"])
                r = l + int(box["width"])
                b = t + int(box["height"])
                label = str(box.get("text") or "ocr").strip()[:40]
                candidates.append((l, t, r, b, label, "ocr"))

        marks: Dict[int, Dict[str, Any]] = {}
        seen_centers: List[Tuple[int, int]] = []
        mark_num = 1
        for l, t, r, b, label, source in candidates:
            if mark_num > max(1, int(max_marks)):
                break
            cl = max(0, min(w - 1, l - origin_x))
            ct = max(0, min(h - 1, t - origin_y))
            cr = max(cl + 1, min(w, r - origin_x))
            cb = max(ct + 1, min(h, b - origin_y))
            if (cr - cl) < 4 or (cb - ct) < 4:
                continue
            cx_local = (cl + cr) // 2
            cy_local = (ct + cb) // 2
            if any(abs(cx_local - sx) < 10 and abs(cy_local - sy) < 10 for sx, sy in seen_centers):
                continue
            seen_centers.append((cx_local, cy_local))

            color = (34, 211, 238, 255) if source == "uia" else (251, 191, 36, 255)
            draw.rectangle([cl, ct, cr, cb], outline=color, width=2)
            tag_text = f"[{mark_num}]"
            tag_w = max(20, len(tag_text) * 7 + 6)
            tag_y = max(0, ct - 14)
            draw.rectangle([cl, tag_y, min(w, cl + tag_w), tag_y + 14], fill=(15, 23, 42, 230))
            draw.text((cl + 3, tag_y + 1), tag_text, fill=color, font=font)

            marks[mark_num] = {
                "x": int(origin_x + cx_local),
                "y": int(origin_y + cy_local),
                "label": label,
                "source": source,
                "bbox": [int(origin_x + cl), int(origin_y + ct), int(origin_x + cr), int(origin_y + cb)],
            }
            mark_num += 1

        self._latest_marks = dict(marks)
        out_buf = io.BytesIO()
        img.convert("RGB").save(out_buf, format="PNG")
        b64 = base64.b64encode(out_buf.getvalue()).decode("ascii")
        return SomAnnotationResult(
            image_base64=b64,
            image_data_url=f"data:image/png;base64,{b64}",
            width=w,
            height=h,
            marks=marks,
        )
