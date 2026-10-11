import cv2
import numpy as np
from PIL import Image
import opennsfw2 as n2

# Loaded once per worker process, mirroring the bird classification model in
# classify_birds.py. Weights are baked into the Docker image at build time
# (see Dockerfile) so no network access is required at runtime.
_model = n2.make_open_nsfw_model()


def nsfw_scores(frames):
    """Score a list of BGR (OpenCV) frames for NSFW probability.

    Returns a list of floats in [0, 1], one per frame, in the same order.
    Empty input returns an empty list.
    """
    if not frames:
        return []

    preprocessed = np.stack([
        n2.preprocess_image(
            Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)),
            n2.Preprocessing.YAHOO,
        )
        for frame in frames
    ])
    predictions = _model.predict(preprocessed, batch_size=8, verbose=0)
    return predictions[:, 1].tolist()
