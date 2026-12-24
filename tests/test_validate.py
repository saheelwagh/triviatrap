from tt import validate

SOURCE = (
    "The Great Emu War was a military operation undertaken in Australia in late 1932.\n"
    "Soldiers armed with Lewis guns tried to cull about 20,000 emus in the Campion district of Western Australia.\n"
    "After more than 2,500 rounds, Major G. P. W. Meredith withdrew \u2014 the emus had won."
)
NORM = validate.normalize(SOURCE)


def test_normalize_quotes_dashes_space_case():
    assert validate.normalize("  The \u201cEmu\u201d   War\u2014won\n") == 'the "emu" war-won'


def test_exact_quote_found():
    assert validate.find_quote("tried to cull about 20,000 emus", NORM)[0] == "exact"


def test_quote_with_curly_quotes_and_line_break_found():
    src = validate.normalize("It was called \u201cthe Great Emu War\u201d by the\nnewspapers of the day.")
    assert validate.find_quote('called "the Great Emu War" by the newspapers', src)


def test_fuzzy_fallback_forgives_hyphenated_line_break():
    src = validate.normalize("Soldiers armed with Lewis guns tried to cull about twenty thou-\nsand emus in the district.")
    assert validate.find_quote("tried to cull about twenty thousand emus in the district", src)[0] == "fuzzy"


def test_invented_quote_rejected():
    assert validate.find_quote("the emus were led by a general named Kevin", NORM) is None


def test_short_quote_rejected():
    assert validate.find_quote("the emus", NORM) is None


def test_numbers_and_names_must_be_in_quote():
    ok = validate.missing_numbers_and_names("About 20,000 emus lived in the Campion district.", "tried to cull about 20,000 emus in the Campion district")
    assert ok == []
    bad = validate.missing_numbers_and_names("Major Meredith fired 9,000 rounds in 1932.", "After more than 2,500 rounds, Major G. P. W. Meredith withdrew")
    assert "9000" in bad and "1932" in bad and "meredith" not in bad
    # a sentence-initial common word passes if the source has it; an invented name does not
    assert validate.missing_numbers_and_names("Soldiers tried to cull emus.", "tried to cull about 20,000 emus", NORM) == []
    assert validate.missing_numbers_and_names("Napoleon tried to cull emus.", "tried to cull about 20,000 emus", NORM) == ["napoleon"]
    assert validate.missing_numbers_and_names("The cull was led by Napoleon.", "tried to cull about 20,000 emus", NORM) == ["napoleon"]


def test_question_ban():
    assert validate.is_question("Which bird won the Great Emu War?")
    assert validate.is_question("Name the major who led the operation")
    assert validate.is_question("Who was the major in charge")
    assert validate.is_question("The emus won the ____ War")
    assert not validate.is_question("The emus won the Great Emu War in 1932.")
    assert not validate.is_question("Who's Who is a reference book first published in 1849.")


def test_check_card_end_to_end():
    reasons, loc = validate.check_card(
        "Soldiers tried to cull about 20,000 emus in Western Australia.",
        "Soldiers armed with Lewis guns tried to cull about 20,000 emus in the Campion district of Western Australia.",
        NORM,
    )
    assert reasons == [] and loc
    reasons, _ = validate.check_card("Which country lost a war to emus?", "The Great Emu War was a military operation undertaken in Australia", NORM)
    assert "fact is phrased as a question" in reasons


def test_sentences_keep_initials_together():
    s = validate.sentences(["After more than 2,500 rounds, Major G. P. W. Meredith withdrew. The emus had won."])
    assert s == ["After more than 2,500 rounds, Major G. P. W. Meredith withdrew.", "The emus had won."]


def test_extend_quote_to_whole_sentences():
    paras = ["The rain ceased by 2 November 1932. Troops were then deployed to Campion with orders to cull the emus.",
             "Nothing else happened that week."]
    sents = validate.sentences(paras)
    src = validate.normalize(" ".join(paras))
    fact = "Troops were deployed to Campion in November 1932."
    fragment = "Troops were then deployed to Campion"
    assert validate.check_card(fact, fragment, src)[0]  # the fragment alone lacks the date
    longer = validate.extend_quote(fact, fragment, sents, src)
    assert longer == "The rain ceased by 2 November 1932. Troops were then deployed to Campion with orders to cull the emus."
    assert validate.check_card(fact, longer, src)[0] == []
    assert validate.extend_quote("Troops reached Perth.", fragment, sents, src) is None  # Perth is nowhere nearby


def test_article_title_counts_as_context():
    quote = "The deployment of soldiers using machine-guns led the media to adopt the name"
    assert validate.missing_numbers_and_names("The Emu War got its name from the media.", quote) == ["emu", "war"]
    assert validate.missing_numbers_and_names("The Emu War got its name from the media.", quote,
                                              context_norm=validate.normalize("Emu War")) == []


def test_stale_flags():
    assert "stale-prone" in validate.stale_flags("It is the tallest building in the world.", 2026)
    assert "recent-year" in validate.stale_flags("The bridge opened in 2025.", 2026)
    assert validate.stale_flags("The war happened in 1932.", 2026) == []
