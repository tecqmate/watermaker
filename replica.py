import mediapipeline

logo_file = "replica-watch-store-logo/replica-watch-store-dark.png"
prefix = "replica-watch"

x_positions = [
    "text_w",
    "(w-text_w)/2",
    "w-text_w*2",
]
y_positions = [
    "h*0.02",
    "(h-text_h)/2",
    "h-text_h*2",
]
labels = [" +91 9152521689 ", " Replica Watch "]

steps = [
    mediapipeline.Square(
        background="black@0.5",
        size=1080,
        margin=50,
    )
]

for x in x_positions:
    for i, y in enumerate(y_positions):
        steps.append(
            mediapipeline.Text(
                value=labels[i % len(labels)],
                x=x,
                y=y,
                color="white@0.9",
                font_file=mediapipeline.DEFAULT_FONT_FILE,
                font_size_expr="w*0.02",
                box_color="black@0.3",
                box_width=20,
            )
        )

steps.append(
    mediapipeline.Logo(
        path=logo_file,
        scale="0.38",
        x="2",
        y="H-h",
    )
)

(
    mediapipeline.Job()
    .add_folders("originals")
    .set_recursive(True)
    .set_output_prefix(prefix)
    .output_pattern_set(mediapipeline.DEFAULT_NAME_PATTERN)
    .use(*steps)
    .run(None)
)