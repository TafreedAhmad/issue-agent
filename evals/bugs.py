"""Planted bugs for evaluating the agent.

Each bug breaks one line of humanize, and comes with the issue a user might write.
`find` must appear exactly once in `file`; the harness checks this and that the
bug makes at least one test fail.
"""

BUGS = [
    {
        "id": "ordinal-13",
        "difficulty": "easy",
        "file": "src/humanize/number.py",
        "find": "digit = 0 if value % 100 in (11, 12, 13) else value % 10",
        "replace": "digit = 0 if value % 100 in (11, 12) else value % 10",
        "title": 'ordinal(13) returns "13rd" instead of "13th"',
        "body": "`humanize.ordinal(13)` gives `'13rd'`. I expected `'13th'`. "
                "11 and 12 are fine, but 113 is also wrong (`'113rd'`).",
    },
    {
        "id": "natural-list-two",
        "difficulty": "easy",
        "file": "src/humanize/lists.py",
        "find": 'return f"{item_list[0]} and {item_list[1]}"',
        "replace": 'return f"{item_list[0]}, {item_list[1]}"',
        "title": "Two-item lists are joined with a comma instead of 'and'",
        "body": "`natural_list(['tea', 'coffee'])` returns `'tea, coffee'`. "
                "It should be `'tea and coffee'`. Three items work as expected.",
    },
    {
        "id": "gnu-size-space",
        "difficulty": "easy",
        "file": "src/humanize/filesize.py",
        "find": 'space = "" if gnu else " "',
        "replace": 'space = " "',
        "title": "GNU-style sizes have an extra space",
        "body": "With `gnu=True`, `naturalsize(3000, gnu=True)` returns `'2.9 K'`. "
                "GNU style (like `ls -sh`) has no space, so it should be `'2.9K'`.",
    },
    {
        "id": "yesterday-says-tomorrow",
        "difficulty": "easy",
        "file": "src/humanize/time.py",
        "find": 'return _("yesterday")',
        "replace": 'return _("tomorrow")',
        "title": "Yesterday's date is shown as 'tomorrow'",
        "body": "I pass yesterday's date to `naturalday` and it prints 'tomorrow'. "
                "Today and tomorrow are correct.",
    },
    {
        "id": "precisedelta-missing-and",
        "difficulty": "easy",
        "file": "src/humanize/time.py",
        "find": 'return _("%s and %s") % (head, tail)',
        "replace": 'return _("%s, %s") % (head, tail)',
        "title": "precisedelta no longer says 'and' before the last unit",
        "body": "`precisedelta(timedelta(days=2, seconds=3633))` now gives "
                "`'2 days, 1 hour, 33 seconds'`. It used to be `'2 days, 1 hour and 33 seconds'`.",
    },
    {
        "id": "size-boundary",
        "difficulty": "medium",
        "file": "src/humanize/filesize.py",
        "find": "if abs_bytes < base:",
        "replace": "if abs_bytes <= base:",
        "title": "A 1000-byte file is shown as '1000 Bytes' instead of '1.0 kB'",
        "body": "Our file browser shows exactly 1000-byte files as '1000 Bytes', "
                "while 1001 bytes shows '1.0 kB'. With `binary=True`, 1024 bytes shows '1024 Bytes' instead of '1.0 KiB'.",
    },
    {
        "id": "negative-one-byte",
        "difficulty": "medium",
        "file": "src/humanize/filesize.py",
        "find": "if abs_bytes == 1 and not gnu:",
        "replace": "if bytes_ == 1 and not gnu:",
        "title": "naturalsize(-1) says '-1 Bytes'",
        "body": "Showing a change in disk usage of -1 byte gives '-1 Bytes'. "
                "+1 correctly gives '1 Byte', so -1 should be '-1 Byte'.",
    },
    {
        "id": "apnumber-ten-crash",
        "difficulty": "medium",
        "file": "src/humanize/number.py",
        "find": "if not 0 <= value < 10:",
        "replace": "if not 0 <= value <= 10:",
        "title": "apnumber(10) crashes",
        "body": "`humanize.apnumber(10)` raises `IndexError: tuple index out of range`. "
                "It should return `'10'`, like other numbers outside 0-9.",
    },
    {
        "id": "intword-negative-sign",
        "difficulty": "medium",
        "file": "src/humanize/number.py",
        "find": 'negative_prefix = "-"',
        "replace": 'negative_prefix = ""',
        "title": "Negative numbers lose their minus sign in intword",
        "body": "A loss of 1.2 million shows as '1.2 million' in our report: "
                "`intword(-1_200_000)` should return '-1.2 million'.",
    },
    {
        "id": "clamp-ceiling",
        "difficulty": "medium",
        "file": "src/humanize/number.py",
        "find": "elif ceil is not None and value > ceil:",
        "replace": "elif ceil is not None and value >= ceil:",
        "title": "clamp marks values equal to the ceiling as above it",
        "body": "`clamp(0.99, format='{:.0%}', ceil=0.99)` returns `'>99%'`. "
                "The value isn't above the ceiling, so I expected `'99%'`.",
    },
    {
        "id": "intcomma-decimals",
        "difficulty": "medium",
        "file": "src/humanize/number.py",
        "find": 'result = f"{value:,.{ndigits}f}"',
        "replace": 'result = f"{value:,.{ndigits}}"',
        "title": "intcomma with decimal places prints scientific notation",
        "body": "`intcomma(1234.5454545, 2)` returns `'1.2e+03'` instead of `'1,234.55'`.",
    },
    {
        "id": "fraction-negative",
        "difficulty": "medium",
        "file": "src/humanize/number.py",
        "find": 'return f"{whole_number:.0f} {abs(numerator):.0f}/{denominator:.0f}"',
        "replace": 'return f"{whole_number:.0f} {numerator:.0f}/{denominator:.0f}"',
        "title": "Negative mixed fractions show two minus signs",
        "body": "`fractional(-1.3)` returns `'-1 -3/10'`. It should read `'-1 3/10'`.",
    },
    {
        "id": "ago-from-now-swapped",
        "difficulty": "hard",
        "file": "src/humanize/time.py",
        "find": 'ago = _("%s from now") if future else _("%s ago")',
        "replace": 'ago = _("%s ago") if future else _("%s from now")',
        "title": "Past times show as 'from now'",
        "body": "Our activity feed now says things like '3 minutes from now' for events that already happened, "
                "and upcoming meetings show 'in the past'-style text like '2 hours ago'.",
    },
    {
        "id": "minutes-truncated",
        "difficulty": "hard",
        "file": "src/humanize/time.py",
        "find": "minutes = round(delta.seconds / 60)",
        "replace": "minutes = delta.seconds // 60",
        "title": "Durations are rounded down to the minute",
        "body": "A 1 minute 50 second video shows as 'a minute' in our player. "
                "I'd expect '2 minutes', since hours already round to the nearest hour.",
    },
    {
        "id": "naturaldate-year-threshold",
        "difficulty": "hard",
        "file": "src/humanize/time.py",
        "find": "if delta.days >= 5 * 365 / 12:",
        "replace": "if delta.days >= 10 * 365 / 12:",
        "title": "Dates about six months away don't show the year",
        "body": "A date 7 months in the future is displayed like 'Jul 21' without a year, "
                "which is confusing. The docs say the year is added for dates more than about five months away.",
    },
]
