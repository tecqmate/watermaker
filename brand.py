"""Shared step configurations for the branded watermark scripts."""

from __future__ import annotations

from dataclasses import dataclass

import mediapipeline as mp


@dataclass
class BrandConfig:
    name: str
    steps: list[mp.Step]
    recursive: bool = False
    prefix: str = ""
    use_pattern: bool = False


def square_brand(name: str, label: str, logo_file: str, scale: str) -> BrandConfig:
    steps: list[mp.Step] = [
        mp.Square(size=1080, margin=50, background="black@0.5")
    ]
    x_positions = ["text_w", "(w-text_w)/2", "w-text_w*2"]
    y_positions = ["h*0.02", "(h-text_h)/2", "h-text_h*2"]
    labels = [f" +91 9152521689 ", f" {label} "]
    for x in x_positions:
        for index, y in enumerate(y_positions):
            steps.append(mp.Text(
                value=labels[index % len(labels)],
                x=x,
                y=y,
                color="white@0.9",
                font_file=mp.DEFAULT_FONT_FILE,
                font_size_expr="w*0.02",
                box_color="black@0.3",
                box_width=20,
            ))
    steps.append(mp.Logo(path=logo_file, scale=scale, x="2", y="H-h"))
    return BrandConfig(
        name=name, steps=steps, recursive=True,
        prefix=name, use_pattern=True,
    )


def animated_brand(name: str, top_text: str, bottom_text: str, bottom_y: str) -> BrandConfig:
    amp = mp.rand_int(2, 5)
    freq = mp.rand_int(1, 3)
    bottom_amp = mp.rand_int(5, 9)
    bottom_freq = mp.rand_int(3, 9)

    x_top = f"(w-text_w)/2 + sin(t*{freq})*{amp}"
    y_top = f"h*0.05 + cos(t*{freq})*{amp}"
    x_bottom = f"(w-text_w)/2 + cos(t*{freq})*{amp}"
    y_bottom = bottom_y.format(amp=bottom_amp, freq=bottom_freq)
    depth = "+7"
    size = "w*0.055"

    steps: list[mp.Step] = [mp.Mobile(background="0xffffff")]
    for value, x, y, color, box in (
        (top_text, x_top + depth, y_top + depth, "black", "#ece8a9"),
        (top_text, x_top, y_top, "black", "#ffd119e6"),
        (bottom_text, x_bottom + depth, y_bottom + depth, "white", "#ed8d8d"),
        (bottom_text, x_bottom, y_bottom, "white", "#eb1e1e"),
    ):
        steps.append(mp.Text(
            value=value, x=x, y=y, color=color,
            font_file=mp.DEFAULT_FONT_FILE,
            font_size_expr=size,
            box_color=box, box_width=20,
            prerender=True,
        ))
    return BrandConfig(name=name, steps=steps)


def get_config(name: str) -> BrandConfig:
    if name == "baggance":
        return square_brand("baggance", "Baggance", "baggance-logo.png", "0.58")
    if name == "opulent":
        return square_brand("opulent", "Opulent Horology", "opulent-horology-logos/logo.png", "0.28")
    if name == "replica":
        return square_brand("replica-watch", "Replica Watch",
                            "replica-watch-store-logo/replica-watch-store-dark.png", "0.38")
    if name == "fashluxee":
        steps: list[mp.Step] = [
            mp.Square(size=1080, margin=50, background="black@0.5"),
            mp.Text(
                value=" +919503021689 ",
                x="(w-text_w)/2", y="h*0.02",
                color="white@0.9", font_file=mp.DEFAULT_FONT_FILE,
                font_size_expr="w*0.05", box_color="black@0.3", box_width=20,
            ),
            mp.Logo(
                path="fashluxee-logos/fashluxee-new-logo-dark-theme.png",
                scale="0.33", x="2", y="H-h",
            ),
        ]
        return BrandConfig(name=name, steps=steps, recursive=True,
                           prefix="fashluxee", use_pattern=True)
    if name == "arvind":
        steps = []
        for y_suffix, box in (("+7", "black@1"), ("", "0xffd119")):
            steps.append(mp.Text(
                value=" +917304164348 ",
                x="w-(text_w+50)" + y_suffix,
                y="h-(text_h+30)" + y_suffix,
                color="black", font_file=mp.DEFAULT_FONT_FILE,
                font_size_expr="w*0.025", box_color=box, box_width=20,
            ))
        return BrandConfig(name=name, steps=[mp.Mobile(background="0xffffff"), *steps])
    if name == "devansh":
        return animated_brand(
            name,
            " youtube.com/@its-devansh-sharma ",
            " Subscribe ",
            "h*0.92 + sin(t*{amp})*{freq}",
        )
    if name == "tecqmate":
        return animated_brand(
            name,
            " youtube.com/@tecqmate ",
            " Subscribe ",
            "(h-text_h) + sin(t*{amp})*{freq}",
        )
    if name == "mobile":
        return BrandConfig(name=name, steps=[mp.Mobile(background="0xffffff")], recursive=True)
    raise ValueError(f"unknown brand: {name}")


BRAND_NAMES = (
    "arvind", "baggance", "devansh", "fashluxee",
    "mobile", "opulent", "replica", "tecqmate",
)
