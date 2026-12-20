"""Exact nominal-field checks shared by mechanical catalogs."""


def _matches(actual, expected):
    # JSON bools must not compare equal to 0 or 1, even within a hole pattern.
    if isinstance(actual, list):
        return (
            isinstance(expected, list)
            and len(actual) == len(expected)
            and all(_matches(a, b) for a, b in zip(actual, expected, strict=True))
        )
    if isinstance(actual, dict):
        return (
            isinstance(expected, dict)
            and actual.keys() == expected.keys()
            and all(_matches(v, expected[k]) for k, v in actual.items())
        )
    return actual == expected and isinstance(actual, bool) == isinstance(expected, bool)


def matches(row, filters):
    return all(k in row and _matches(row[k], v) for k, v in filters.items())


def check_part(row, filters):
    unknown = sorted(filters.keys() - row.keys())
    conflicts = sorted(k for k in filters.keys() & row.keys() if not _matches(row[k], filters[k]))
    return dict(
        sku=row["sku"],
        kind=row["kind"],
        state="fail" if conflicts else "unknown" if unknown else "pass",
        scope=f"requested nominal {row['kind']} fields only",
        conflicts=conflicts,
        unknown=unknown,
        manufacturing_released=False,
    )
