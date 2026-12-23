from domain.a import flag_a


def flag_b() -> str:
    return "b" + flag_a()
