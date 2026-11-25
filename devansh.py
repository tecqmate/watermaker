import mediapipeline

amp = mediapipeline.rand_int(2, 5)
freq = mediapipeline.rand_int(1, 3)

top_text = " youtube.com/@its-devansh-sharma "
bottom_text = " Subscribe "

x_top = f"(w-text_w)/2 + sin(t*{freq})*{amp}"
y_top = f"h*0.05 + cos(t*{freq})*{amp}"

x_bottom = f"(w-text_w)/2 + cos(t*{freq})*{amp}"
bottom_amp = mediapipeline.rand_int(5, 9)
bottom_freq = mediapipeline.rand_int(3, 9)
y_bottom = f"h*0.92 + sin(t*{bottom_amp})*{bottom_freq}"

depth = "+7"
font_size = "w*0.055"
box_width = 20

(
    mediapipeline.Job()
    .add_folders("originals")
    .use(
        mediapipeline.Mobile(background="0xffffff"),
        mediapipeline.Text(
            value=top_text,
            x=x_top + depth,
            y=y_top + depth,
            color="black",
            font_file=mediapipeline.DEFAULT_FONT_FILE,
            font_size_expr=font_size,
            box_color="#ece8a9",
            box_width=box_width,
        ),
        mediapipeline.Text(
            value=top_text,
            x=x_top,
            y=y_top,
            color="black",
            font_file=mediapipeline.DEFAULT_FONT_FILE,
            font_size_expr="w*0.055",
            box_color="#ffd119e6",
            box_width=box_width,
        ),
        mediapipeline.Text(
            value=bottom_text,
            x=x_bottom + depth,
            y=y_bottom + depth,
            color="white",
            font_file=mediapipeline.DEFAULT_FONT_FILE,
            font_size_expr="w*0.055",
            box_color="#ed8d8d",
            box_width=box_width,
        ),
        mediapipeline.Text(
            value=bottom_text,
            x=x_bottom,
            y=y_bottom,
            color="white",
            font_file=mediapipeline.DEFAULT_FONT_FILE,
            font_size_expr="w*0.055",
            box_color="#eb1e1e",
            box_width=box_width,
        ),
        # No logo step is needed when logo_file is null.
    )
    .run(None)
)