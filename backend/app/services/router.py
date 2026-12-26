from dataclasses import dataclass
from typing import Literal

RouteName = Literal["lab_recolor", "fashn_v1_6", "gemini_flash_image"]


@dataclass(frozen=True)
class RoutingInput:
    has_logo_or_text: bool = False
    has_complex_print: bool = False
    recolor_safe: bool = False
    is_base_variant: bool = False
    garment_photo_type: str = "unknown"
    has_base_render_cached: bool = False
    category: str = "tops"


@dataclass(frozen=True)
class RouteDecision:
    route: RouteName
    reason: str
    estimated_cost_tier: Literal["zero", "standard", "premium"]


def choose_route(data: RoutingInput) -> RouteDecision:
    # Rule 1: Plain non-base variant with cached base -> Rs. 0 recolor
    if (
        data.recolor_safe
        and not data.is_base_variant
        and not data.has_logo_or_text
        and not data.has_complex_print
        and data.has_base_render_cached
    ):
        return RouteDecision(
            route="lab_recolor",
            reason="recolor_safe_variant_with_cached_base",
            estimated_cost_tier="zero",
        )

    # Rule 2: Logos, text, or complex prints -> FASHN v1.6
    if data.has_logo_or_text or data.has_complex_print:
        return RouteDecision(
            route="fashn_v1_6",
            reason="logo_or_complex_print_detected",
            estimated_cost_tier="premium",
        )

    # Rule 3: Plain flat-lay top -> Gemini Flash Image
    if data.garment_photo_type == "flat_lay" and data.category == "tops":
        return RouteDecision(
            route="gemini_flash_image",
            reason="plain_flat_lay_top",
            estimated_cost_tier="standard",
        )

    return RouteDecision(
        route="gemini_flash_image",
        reason="default_plain_garment",
        estimated_cost_tier="standard",
    )