import mediapipeline

bottom_text = " +917304164348 "
x_bottom = "w-(text_w+50)"
y_bottom = "h-(text_h+30)"

(
    mediapipeline.Job()
    .add_folders("originals")
    .use(
        mediapipeline.Mobile(background="0xffffff"),
        mediapipeline.Text(
            value=bottom_text,
            x=x_bottom + "+7",
            y=y_bottom + "+7",
            color="black",
            font_file=mediapipeline.DEFAULT_FONT_FILE,
            font_size_expr="w*0.025",
            box_color="black@1",
            box_width=20,
        ),
        mediapipeline.Text(
            value=bottom_text,
            x=x_bottom,
            y=y_bottom,
            color="black",
            font_file=mediapipeline.DEFAULT_FONT_FILE,
            font_size_expr="w*0.025",
            box_color="0xffd119",
            box_width=20,
        ),
        # No logo step is needed when logo_file is null.
    )
    .run(None)
)