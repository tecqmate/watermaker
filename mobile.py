import mediapipeline

(
    mediapipeline.Job()
    .add_folders("originals")
    .set_recursive(True)
    .use(
        mediapipeline.Mobile(
            background="0xffffff",
        )
    )
    .run()
)