def bigram_tokens(text):
    # 用 ASCII 编码保留空格、符号和 Unicode 字符之间的精确区别。
    return " ".join(f"g{ord(left):06x}{ord(right):06x}" for left, right in zip(text, text[1:]))


def keyword_matches(db, groups, query):
    if len(query) <= 2:
        matches = ((group, 0.0) for group in groups.values() if query in group["text"])
    else:
        db.execute(
            "CREATE VIRTUAL TABLE temp.keyword_terms USING fts5(group_key UNINDEXED, grams, tokenize='ascii')"
        )
        db.executemany(
            "INSERT INTO temp.keyword_terms(group_key, grams) VALUES (?, ?)",
            ((key, bigram_tokens(group["text"])) for key, group in groups.items()),
        )
        rows = db.execute(
            """SELECT group_key, -bm25(keyword_terms) AS score
               FROM temp.keyword_terms WHERE keyword_terms MATCH ?""",
            (f'"{bigram_tokens(query)}"',),
        )
        matches = ((groups[row["group_key"]], row["score"]) for row in rows
                   if query in groups[row["group_key"]]["text"])
    ranked = sorted(
        ((group, score) for group, score in matches),
        key=lambda item: (item[0]["text"] != query, -item[1], len(item[0]["text"]), item[0]["text"]),
    )
    return [dict(group, score=score) for group, score in ranked[:10]]
