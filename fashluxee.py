import mediapipeline

steps = [
    mediapipeline.Square(
        background="black@0.5",
        size=1080,
        margin=50,
    ),
    mediapipeline.Text(
        value=" +919503021689 ",
        x="(w-text_w)/2",
        y="h*0.02",
        color="white@0.9",
        font_file=mediapipeline.DEFAULT_FONT_FILE,
        font_size_expr="w*0.05",
        box_color="black@0.3",
        box_width=20,
    ),
    mediapipeline.Logo(
        path="fashluxee-logos/fashluxee-new-logo-dark-theme.png",
        scale="0.33",
        x="2",
        y="H-h",
    ),
]

(
    mediapipeline.Job()
    .add_folders("originals")
    .set_recursive(True)
    .set_output_prefix("fashluxee")
    .output_pattern_set(mediapipeline.DEFAULT_NAME_PATTERN)
    .use(*steps)
    .run()
)