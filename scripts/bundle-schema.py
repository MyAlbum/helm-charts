#!/usr/bin/env python3
"""Bundle the values schema of the common chart into one self-contained file.

Helm 3.22.2 and 4.3.3 and later no longer resolve a `$ref` to an http(s):// or file:// location in
values.schema.json, so a chart's schema has to carry every definition itself. The sources stay as they
are: charts/common/values.schema.src.json and charts/common/schemas/*.json, which point at each other
with relative refs. This script copies every schema file it reaches into `definitions`, rewrites each
ref to `#/definitions/<file>/...`, drops `$id`, and writes the result to common and its test-chart.

    python3 scripts/bundle-schema.py           # write the bundled schemas
    python3 scripts/bundle-schema.py --check   # exit 1 when a bundled schema is out of date
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COMMON = ROOT / "charts" / "common"
SOURCE = COMMON / "values.schema.src.json"
SCHEMAS = COMMON / "schemas"
OUTPUTS = [
    COMMON / "values.schema.json",
    COMMON / "test-chart" / "values.schema.json",
]


def split_ref(ref, current):
    """Return (file stem, JSON pointer) for a ref made in `current` (a stem, or None for the root)."""
    target, _, pointer = ref.partition("#")
    if pointer and not pointer.startswith("/"):
        raise ValueError(f"unsupported $ref {ref!r}: only JSON pointers are supported")
    if not target:
        if current is None:
            raise ValueError(f"unsupported $ref {ref!r} in the root schema")
        return current, pointer
    if "://" in target:
        raise ValueError(f"external $ref {ref!r} is not allowed")
    path = (SCHEMAS if current is not None else COMMON) / target
    path = path.resolve()
    if path.parent != SCHEMAS or path.suffix != ".json":
        raise ValueError(f"$ref {ref!r} does not point at a file in {SCHEMAS.relative_to(ROOT)}")
    return path.stem, pointer


def rewrite(node, current, pending):
    """Rewrite every $ref under `node` in place, and queue the files they point at."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "$ref" and isinstance(value, str):
                stem, pointer = split_ref(value, current)
                pending.add(stem)
                node[key] = f"#/definitions/{stem}{pointer}"
            else:
                rewrite(value, current, pending)
    elif isinstance(node, list):
        for item in node:
            rewrite(item, current, pending)


def resolve(document, ref):
    node = document
    for token in ref[2:].split("/"):
        token = token.replace("~1", "/").replace("~0", "~")
        if isinstance(node, list):
            node = node[int(token)]
        elif isinstance(node, dict) and token in node:
            node = node[token]
        else:
            raise KeyError(ref)
    return node


def collect_refs(node, found):
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "$ref" and isinstance(value, str):
                found.append(value)
            else:
                collect_refs(value, found)
    elif isinstance(node, list):
        for item in node:
            collect_refs(item, found)


def bundle():
    root = json.loads(SOURCE.read_text())
    root.pop("$id", None)
    if "definitions" in root:
        raise ValueError(f"{SOURCE.name} already has `definitions`; the bundle needs that key")

    pending, done, definitions = set(), set(), {}
    rewrite(root, None, pending)
    while pending - done:
        stem = sorted(pending - done)[0]
        done.add(stem)
        schema = json.loads((SCHEMAS / f"{stem}.json").read_text())
        if "$id" in schema:
            raise ValueError(f"{stem}.json has an $id, which would change how its refs resolve")
        rewrite(schema, stem, pending)
        definitions[stem] = schema
    root["definitions"] = {stem: definitions[stem] for stem in sorted(definitions)}

    refs = []
    collect_refs(root, refs)
    for ref in refs:
        if not ref.startswith("#/definitions/"):
            raise ValueError(f"$ref {ref!r} left after bundling")
        try:
            resolve(root, ref)
        except (KeyError, IndexError, ValueError):
            raise ValueError(f"$ref {ref!r} points at nothing") from None
    return json.dumps(root, indent=2, ensure_ascii=False) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="only check that the bundled schemas are up to date")
    args = parser.parse_args()

    try:
        bundled = bundle()
    except (ValueError, OSError, json.JSONDecodeError) as error:
        print(f"bundle-schema: {error}", file=sys.stderr)
        return 1

    stale = [path for path in OUTPUTS if not path.exists() or path.read_text() != bundled]
    if args.check:
        for path in stale:
            print(f"bundle-schema: {path.relative_to(ROOT)} is out of date, run scripts/bundle-schema.py", file=sys.stderr)
        return 1 if stale else 0
    for path in stale:
        path.write_text(bundled)
        print(f"wrote {path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
