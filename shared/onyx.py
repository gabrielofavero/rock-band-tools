"""Helpers for editing Onyx song projects."""


def set_rb3_target(config, yaml):
    text = config.read_text(encoding="utf-8-sig")
    document = yaml.compose(text)
    if not isinstance(document, yaml.MappingNode) or document.flow_style:
        raise ValueError("Onyx did not create the expected song project.")
    entries = {key.value: (key, value) for key, value in document.value}
    plans = entries.get("plans")
    if plans is None or not isinstance(plans[1], yaml.MappingNode) or not plans[1].value:
        raise ValueError("Onyx did not create a song project with an audio plan.")
    target = "targets:\n  rb3:\n    game: rb3\n"
    # Preserve Onyx's YAML scalars. PyYAML 1.1 can interpret a title like 12:51 as a number.
    if "targets" in entries:
        key, value = entries["targets"]
        text = text[:key.start_mark.index] + target + text[value.end_mark.index:]
    else:
        end = document.end_mark.index
        text = text[:end].rstrip() + "\n" + target + text[end:]
    config.write_text(text, encoding="utf-8")
