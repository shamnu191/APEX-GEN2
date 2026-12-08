"""Validation errors shared by the Item Master and its internal unit resolver."""


class ItemValidationError(ValueError):
    def __init__(self, message, *, choices=None):
        super().__init__(message)
        self.choices = list(choices or ())


class ItemDuplicateError(ItemValidationError):
    pass
