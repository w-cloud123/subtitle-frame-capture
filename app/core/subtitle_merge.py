def merge_subtitle_samples(samples):
    occurrences = []
    previous_text = ()
    for sample in samples:
        text = tuple(line["text"] for line in sample["lines"])
        if text:
            if text == previous_text:
                occurrences[-1]["end"] = sample["time"]
            else:
                occurrences.append({
                    "text": "\n".join(text),
                    "start": sample["time"],
                    "end": sample["time"],
                })
        previous_text = text
    return occurrences
