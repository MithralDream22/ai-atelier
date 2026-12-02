from atelier import search


def test_split_terms_respects_quotes():
    assert search.split_terms('blue hair, "a, b", -smile') == ["blue hair", "a, b", "-smile"]


def test_fields_and_exclusion():
    clauses, args = search.build("char:maid, -nsfw, seed:42, steps:>20", trigram=True)
    assert len(clauses) == 4
    assert clauses[0].startswith("i.id IN") and args[0] == 'chars : "maid"'
    assert clauses[1].startswith("i.id NOT IN") and args[1] == '{base chars} : "nsfw"'
    assert "i.seed = ?" in clauses[2] and args[2] == 42.0
    assert "i.steps > ?" in clauses[3] and args[3] == 20.0


def test_unknown_prefix_is_prompt_text():
    clauses, args = search.build("artist:zask", trigram=True)
    assert args == ['{base chars} : "artist:zask"']


def test_short_terms_fall_back_to_like():
    clauses, args = search.build("ok", trigram=True)
    assert "LIKE" in clauses[0] and args == ["%ok%", "%ok%"]


def test_underscore_and_case_normalised():
    _, args = search.build("Blue_Hair", trigram=True)
    assert args == ['{base chars} : "blue hair"']
