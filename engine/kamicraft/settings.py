from typing import Literal

from pydantic import BaseModel, Field

PAPER_MM = {
    "A4": (210.0, 297.0),
    "A3": (297.0, 420.0),
    "B5": (176.0, 250.0),
    "Letter": (215.9, 279.4),
}


class Settings(BaseModel):
    """Single source of truth for every user-adjustable option (shared with the website)."""

    height_mm: float = Field(150.0, ge=10, le=2000)
    up_axis: Literal["auto", "x", "y", "z"] = "auto"
    paper: Literal["A4", "A3", "B5", "Letter"] = "A4"
    landscape: bool = False
    max_faces: int = Field(200, ge=12, le=5000)
    color_mode: Literal["texture", "lineart"] = "texture"
    flap_height_mm: float = Field(7.0, ge=3, le=20)
    flap_angle_deg: float = Field(50.0, ge=30, le=80)
    margin_mm: float = Field(10.0, ge=5, le=30)
    bleed_mm: float = Field(0.5, ge=0, le=3)
    # Faces within coplanar_deg of each other are one flat patch (never split into triangles).
    coplanar_deg: float = Field(0.3, ge=0.01, le=5)
    # Neighbours bending by less than smooth_deg form one smooth (curved) region whose strip
    # boundaries are drawn as faint "soft" folds instead of mountain/valley folds.
    smooth_deg: float = Field(20.0, ge=5, le=45)
    numbering: bool = True
    language: Literal["ja", "en"] = "ja"
    model_name: str | None = None
    search_seconds: float = Field(4.0, ge=0, le=60)  # time budget for comparing unfoldings
    max_candidates: int = Field(300, ge=1, le=5000)

    def page_size(self) -> tuple[float, float]:
        w, h = PAPER_MM[self.paper]
        return (h, w) if self.landscape else (w, h)
