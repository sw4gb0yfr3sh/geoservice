"""Validate requested operator edits in the GIS image where the shared YAML schema lives."""
import json
import sys

import yaml

from local_gis.maps.styles import Loader
from local_gis.operator_config import OperatorConfig, parse_operator


def edit(text, action, values):
    original = parse_operator(text.encode())
    nodes = {k.value: v for k, v in yaml.compose(text, Loader=Loader).value}
    edits = []
    comment_warning = False

    def replace(node, new):
        # A block collection's end mark can include comments belonging to the next field.
        last = node
        while not isinstance(last, yaml.ScalarNode) and not last.flow_style:
            item = last.value[-1]
            last = item[1] if isinstance(item, tuple) else item
        start, end = node.start_mark.index, last.end_mark.index
        edits.append((start, end, new))
        return "#" in text[start:end]

    expected = original.model_dump()
    if action == "choose":
        expected["selected_areas"] = values
        comment_warning = replace(nodes["selected_areas"], json.dumps(values))
    else:
        name, path, default = values
        expected["pack_locations"][name] = path
        locations = nodes["pack_locations"]
        current = dict((k.value, v) for k, v in locations.value)
        if name in current:
            replace(current[name], json.dumps(path))
        elif locations.flow_style:
            end = locations.end_mark.index - 1
            edits.append((end, end, ", " + json.dumps(name) + ": " + json.dumps(path)))
        else:
            last = locations.value[-1][1].end_mark.index
            end = text.find("\n", last)
            if end < 0:
                end = len(text)
            indent = locations.value[0][0].start_mark.column
            newline = "\r\n" if "\r\n" in text else "\n"
            if end > 0 and text[end - 1] == "\r":
                end -= 1
            edits.append((end, end, newline + " " * indent + name + ": " + json.dumps(path)))
        if default == "default":
            expected["default_pack_location"] = name
            replace(nodes["default_pack_location"], json.dumps(name))
    model = OperatorConfig.model_validate(expected)
    for start, end, value in sorted(edits, reverse=True):
        text = text[:start] + value + text[end:]
    if parse_operator(text.encode()) != model:
        raise ValueError("This YAML layout needs a manual edit.")
    return {"text": text, "comment_warning": comment_warning}


if __name__ == "__main__":
    try:
        print(json.dumps(edit(sys.stdin.buffer.read(65537).decode(), sys.argv[1], sys.argv[2:])))
    except (ValueError, KeyError, yaml.YAMLError, RecursionError) as exc:
        sys.exit(f"Operator configuration edit refused: {exc}")
