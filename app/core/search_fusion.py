RRF_K = 60


def fuse_rankings(query, rankings):
    candidates = {}
    scores = {}
    for results in rankings:
        for rank, result in enumerate(results, 1):
            text = result["text"]
            candidates.setdefault(text, result)
            scores[text] = scores.get(text, 0.0) + 1 / (RRF_K + rank)

    texts = sorted(candidates, key=lambda text: (
        text != query, query not in text, -scores[text], text,
    ))
    return [
        {"text": text, "occurrences": candidates[text]["occurrences"], "score": scores[text]}
        for text in texts[:10]
    ]
