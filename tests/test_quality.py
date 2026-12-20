from nieuwsbot.quality import copied_too_much, longest_copied_run

BRON = ("Microsoft heeft een noodpatch uitgebracht voor een kwetsbaarheid in Exchange Server "
        "die al actief wordt misbruikt door aanvallers om toegang te krijgen tot mailservers "
        "van organisaties wereldwijd.")


def test_longest_run_counts_words_case_insensitive():
    size, frag = longest_copied_run("Volgens Tweakers heeft MICROSOFT een noodpatch uitgebracht.", BRON)
    # "heeft MICROSOFT" staat in de bron in andere volgorde; langste reeks is 3 woorden
    assert (size, frag) == (3, "een noodpatch uitgebracht")


def test_own_words_pass():
    eigen = ("Microsoft dicht buiten de vaste cyclus een lek in Exchange Server. "
             "Aanvallers gebruiken het al om binnen te komen bij mailservers.")
    assert copied_too_much(eigen, [BRON], 20) is None


def test_long_copy_detected():
    kopie = "Volgens Tweakers: " + BRON
    frag = copied_too_much(kopie, ["andere bron", BRON], 20)
    assert frag is not None and frag.startswith("microsoft heeft een noodpatch")


def test_one_sentence_quote_allowed():
    citaat = 'Microsoft meldt dat het lek "al actief wordt misbruikt door aanvallers".'
    assert copied_too_much(citaat, [BRON], 20) is None


def test_empty_inputs():
    assert longest_copied_run("", BRON) == (0, "")
    assert copied_too_much("tekst", [], 20) is None
