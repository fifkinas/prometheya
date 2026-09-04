"""The Ukrainian count form, pinned at the numbers that get it wrong.

The teens are the reason this is a function and not an `if n == 1`: 11, 12, 13
and 14 end in 1..4 and still take the many-form, which is how «11 днів» turns
into «11 день» in every implementation that stops at the last digit.
"""

from core.plural import plural

DAYS = ("день", "дні", "днів")


class TestTheFormAgreesWithTheNumber:
    def test_one_and_everything_ending_in_one(self):
        assert plural(1, *DAYS) == "день"
        assert plural(21, *DAYS) == "день"
        assert plural(101, *DAYS) == "день"

    def test_two_through_four_and_their_decades(self):
        assert plural(2, *DAYS) == "дні"
        assert plural(3, *DAYS) == "дні"
        assert plural(4, *DAYS) == "дні"
        assert plural(22, *DAYS) == "дні"
        assert plural(104, *DAYS) == "дні"

    def test_five_upwards(self):
        assert plural(5, *DAYS) == "днів"
        assert plural(9, *DAYS) == "днів"
        assert plural(25, *DAYS) == "днів"

    def test_the_teens_take_the_many_form_despite_their_last_digit(self):
        for n in (11, 12, 13, 14):
            assert plural(n, *DAYS) == "днів", n
        # …and the exception is the teens themselves, not the hundreds above
        # them: 111 is a teen, 121 is not.
        assert plural(111, *DAYS) == "днів"
        assert plural(121, *DAYS) == "день"

    def test_zero_takes_the_many_form(self):
        """«0 днів». No caller counts zero — every one of them guards on a
        non-empty count first — but a helper that answered «0 день» would be
        waiting for the first one that forgets."""
        assert plural(0, *DAYS) == "днів"

    def test_whole_forms_so_an_adjective_can_decline_too(self):
        """The number governs more than the noun: this is why callers pass
        three complete words rather than a stem."""
        forms = ("робочий день", "робочі дні", "робочих днів")
        assert plural(1, *forms) == "робочий день"
        assert plural(3, *forms) == "робочі дні"
        assert plural(5, *forms) == "робочих днів"
