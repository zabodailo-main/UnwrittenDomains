"""Turns lines of JSON into speech. The game starts it with the Python that has Kokoro.

It runs outside of the game's own Python and must not import anything from the game. Each line
on the standard input has ``text``, ``voice``, ``lang``, ``speed`` and ``path``. The answer is
one line, ``ok`` or ``failed``. It ends when the input does, so it never outlives the game.
"""

from __future__ import annotations

import json
import os
import sys
import wave


def main() -> None:
    answers = os.fdopen(os.dup(1), "w")
    os.dup2(2, 1)  # What the libraries print must not look like an answer.
    import numpy as np
    from kokoro_onnx import Kokoro

    voice = Kokoro(sys.argv[1], sys.argv[2])
    for line in sys.stdin:
        answer = "ok"
        try:
            order = json.loads(line)
            samples, rate = voice.create(
                order["text"], voice=order["voice"], speed=order["speed"], lang=order["lang"]
            )
            data = (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()
            with wave.open(order["path"], "wb") as out:
                out.setnchannels(1)
                out.setsampwidth(2)
                out.setframerate(rate)
                out.writeframes(data)
        except Exception as exc:
            print(exc, file=sys.stderr)
            answer = "failed"
        answers.write(answer + "\n")
        answers.flush()


if __name__ == "__main__":
    main()
