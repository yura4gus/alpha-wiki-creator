from domain.b import flag_b


def flag_a() -> str:
    return "a" + flag_b()
