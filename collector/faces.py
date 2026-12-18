"""Leave out news images that show a person's face.

The dashboard uses publisher images only as illustrations. Photos of identifiable people
(public figures included) are not reused: an image with a clearly visible face is dropped
and the story shows the neutral fallback card instead."""
import cv2
import numpy as np

_CASCADES = None

def _load():
    global _CASCADES
    if _CASCADES is None:
        base = cv2.data.haarcascades
        _CASCADES = [cv2.CascadeClassifier(base + n) for n in
                     ('haarcascade_frontalface_default.xml', 'haarcascade_frontalface_alt2.xml', 'haarcascade_profileface.xml')]
    return _CASCADES

def has_face(pil_image, min_frac=0.045):
    """True when a face at least min_frac of the image width is detected."""
    g = cv2.cvtColor(np.array(pil_image.convert('RGB')), cv2.COLOR_RGB2GRAY)
    g = cv2.equalizeHist(g)
    w = g.shape[1]
    m = max(24, int(w * min_frac))
    for c in _load():
        if len(c.detectMultiScale(g, scaleFactor=1.1, minNeighbors=5, minSize=(m, m))):
            return True
    return False
