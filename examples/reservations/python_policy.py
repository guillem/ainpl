"""Pure decisions for the reservation service's integer result ABI."""

INVALID = 0
BOOKED = 1
ALREADY_BOOKED = 2
CONFLICT = 3
DELETE_HOLD = 4
NOT_FOUND = 5
FORBIDDEN = 6
CONFIRMATION_REQUIRED = 7


def book_result(actor: int, owner: int, inserted: bool) -> int:
    """Classify the insert result and the effective owner read in its transaction."""
    if actor <= 0 or owner <= 0:
        return INVALID
    if inserted:
        return BOOKED if actor == owner else INVALID
    return ALREADY_BOOKED if actor == owner else CONFLICT


def cancel_plan(actor: int, owner: int, confirmed: bool) -> int:
    """Release an existing hold only when its owner confirms cancellation."""
    if actor <= 0 or owner < 0:
        return INVALID
    if owner == 0:
        return NOT_FOUND
    if actor != owner:
        return FORBIDDEN
    return DELETE_HOLD if confirmed else CONFIRMATION_REQUIRED
