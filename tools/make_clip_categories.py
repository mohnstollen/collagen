"""Compute the text side of the photo categories once (developer tool).

The NAS only runs the CLIP image model; the category descriptions are turned
into embeddings here and shipped as ``src/collagen/data/clip_kategorien.npz``.

    pip install onnxruntime tokenizers
    python tools/make_clip_categories.py MODELLORDNER   # with textual/model.onnx, textual/tokenizer.json
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

# key, German label, unwanted in a collage?, descriptions
CATEGORIES = [
    ("screenshot", "Screenshot", True, ["a screenshot of a phone screen", "a screenshot of a computer screen",
                                        "a screenshot of an app with text and buttons"]),
    ("dokument", "Dokument", True, ["a photo of a document", "a photo of a page of printed text",
                                    "a photo of a form", "a photo of a letter"]),
    ("beleg", "Kassenzettel/Ticket", True, ["a photo of a receipt", "a photo of a ticket", "a photo of an invoice"]),
    ("display", "Bildschirm/Display", True, ["a photo of a computer monitor", "a photo of a device display",
                                            "a photo of a bike computer display", "a photo of a tv screen"]),
    ("code", "Etikett/Code", True, ["a photo of a product label", "a photo of a barcode", "a photo of a qr code"]),
    ("versehen", "versehentlich", True, ["an accidental photo of the floor", "a photo taken by accident inside a pocket",
                                         "a completely black photo", "a blurry photo of a finger"]),
    ("menschen", "Menschen", False, ["a photo of people", "a group photo of friends", "a photo of a family"]),
    ("portraet", "Porträt", False, ["a portrait of a person", "a selfie", "a close-up photo of a face"]),
    ("kind", "Kinder", False, ["a photo of a child playing", "a photo of a kid", "a photo of children"]),
    ("landschaft", "Landschaft", False, ["a landscape photo", "a photo of fields and meadows",
                                         "a photo of hills and forest"]),
    ("blumen", "Blumen/Pflanzen", False, ["a photo of flowers", "a close-up photo of a plant", "a photo of a garden"]),
    ("himmel", "Himmel/Sonnenuntergang", False, ["a photo of a sunset", "a photo of the sky with clouds",
                                                 "a photo of the moon at night"]),
    ("wasser", "Wasser", False, ["a photo of a lake", "a photo of the sea", "a photo of a river"]),
    ("winter", "Schnee/Winter", False, ["a snowy winter landscape", "a photo of snow and frost"]),
    ("herbst", "Herbst", False, ["a photo of autumn leaves", "a photo of colorful autumn trees"]),
    ("tier", "Tiere", False, ["a photo of an animal", "a photo of a cat", "a photo of a dog", "a photo of a bird"]),
    ("essen", "Essen", False, ["a photo of food", "a photo of a cake", "a photo of a meal on a plate"]),
    ("stadt", "Stadt/Gebäude", False, ["a photo of a city street", "a photo of a building", "a photo of a church"]),
    ("feier", "Feier", False, ["a photo of a party", "a birthday celebration", "a christmas celebration"]),
    ("sport", "Sport/Ausflug", False, ["a photo of a bicycle tour", "a photo of people hiking",
                                       "a photo of people doing sports"]),
    ("basteln", "Basteln/Spielzeug", False, ["a photo of toys", "a photo of handicrafts", "a photo of a child's drawing"]),
    ("fahrzeug", "Fahrzeuge", False, ["a photo of a car", "a photo of a train", "a photo of a tractor"]),
    ("innen", "Innenraum", False, ["a photo of a room interior", "a photo of a living room"]),
]


def main(model_dir: str) -> None:
    import onnxruntime as ort
    from tokenizers import Tokenizer

    d = Path(model_dir)
    tok = Tokenizer.from_file(str(d / "textual" / "tokenizer.json"))
    sess = ort.InferenceSession(str(d / "textual" / "model.onnx"), providers=["CPUExecutionProvider"])

    def encode(text: str) -> np.ndarray:
        ids = tok.encode(text).ids[:77]
        arr = np.zeros((1, 77), dtype=np.int32)
        arr[0, : len(ids)] = ids
        e = sess.run(None, {"text": arr})[0][0]
        return e / np.linalg.norm(e)

    embs = []
    for _key, _label, _junk, texts in CATEGORIES:
        e = np.mean([encode(t) for t in texts], axis=0)
        embs.append(e / np.linalg.norm(e))
    out = Path(__file__).resolve().parents[1] / "src" / "collagen" / "data" / "clip_kategorien.npz"
    np.savez_compressed(
        out,
        keys=np.array([c[0] for c in CATEGORIES]),
        labels=np.array([c[1] for c in CATEGORIES]),
        junk=np.array([c[2] for c in CATEGORIES]),
        emb=np.array(embs, dtype=np.float32),
    )
    print(f"{len(CATEGORIES)} Kategorien -> {out}")


if __name__ == "__main__":
    main(sys.argv[1])
