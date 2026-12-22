def refine_subtitle_boundaries(occurrences, samples, read_window):
    """read_window 返回按时间排序的 (实际帧时间, 识别回调)。"""
    times = [sample["time"] for sample in samples]
    positions = {timestamp: index for index, timestamp in enumerate(times)}
    refined = []
    for occurrence in occurrences:
        record = occurrence.copy()
        first = positions[record["start"]]
        last = positions[record["end"]]
        if first > 0:
            window = read_window(times[first - 1], times[first])
            for timestamp, read_text in reversed(window):
                if read_text() != record["text"]:
                    break
                record["start"] = timestamp
        if last + 1 < len(times):
            window = read_window(times[last], times[last + 1])
            for timestamp, read_text in window:
                if read_text() != record["text"]:
                    break
                record["end"] = timestamp
        refined.append(record)
    return refined
