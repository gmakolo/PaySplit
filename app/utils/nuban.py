"""Structural NUBAN check-digit validation for 3-digit bank codes."""

_WEIGHTS = (3, 7, 3, 3, 7, 3, 3, 7, 3, 3, 7, 3, 3, 7, 3)


def is_valid_nuban(bank_code: str, account_number: str) -> bool:
    """Validate the CBN NUBAN check digit; this does not verify account ownership."""
    if len(bank_code) not in {3, 5} or not bank_code.isdigit():
        return False
    if len(account_number) != 10 or not account_number.isdigit():
        return False
    institution_code = "000" + bank_code if len(bank_code) == 3 else "9" + bank_code
    check_input = institution_code + account_number[:9]
    checksum = sum(int(digit) * weight for digit, weight in zip(check_input, _WEIGHTS))
    expected_digit = (10 - checksum % 10) % 10
    return int(account_number[-1]) == expected_digit
