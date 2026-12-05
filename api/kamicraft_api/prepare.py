"""Do the one-time work for the samples while the server image is built, not while a visitor waits
(a free server has very little CPU): write the sample files and the list the website asks for.

    python -m kamicraft_api.prepare
"""

from __future__ import annotations

import json

from kamicraft.samples import write_all

from . import main


def prepare() -> None:
    write_all(main.SAMPLES)
    index = {"engine": main.ENGINE_VERSION, "groups": main.build_sample_list()}
    (main.SAMPLES / main.SAMPLE_INDEX).write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
    main._check_baked()


if __name__ == "__main__":
    prepare()
