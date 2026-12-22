def substring_edit_distance(query, text):
    # 第一行置零以跳过任意前缀，最后一行取最小值以跳过后缀。
    previous = [0] * (len(text) + 1)
    for index, char in enumerate(query, 1):
        current = [index]
        for column, target in enumerate(text, 1):
            current.append(min(
                previous[column] + 1,
                current[column - 1] + 1,
                previous[column - 1] + (char != target),
            ))
        previous = current
    return min(previous)


def fuzzy_matches(groups, query):
    max_edits = int(len(query) >= 3)
    ranked = []
    for group in groups.values():
        text = group["text"]
        if query in text:
            distance = 0
        elif max_edits and len(text) >= len(query) - max_edits:
            distance = substring_edit_distance(query, text)
        else:
            continue
        if distance <= max_edits:
            ranked.append((group, distance))
    ranked.sort(key=lambda item: (
        item[0]["text"] != query, item[1], abs(len(item[0]["text"]) - len(query)), item[0]["text"],
    ))
    return [
        dict(group, score=1 - distance / len(query), edit_distance=distance)
        for group, distance in ranked[:10]
    ]
