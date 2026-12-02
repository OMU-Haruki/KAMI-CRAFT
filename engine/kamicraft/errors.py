class KamiError(Exception):
    """A user-facing failure. `code` is translated by the website; `params` fill the message."""

    def __init__(self, code: str, message: str = "", **params):
        super().__init__(message or code)
        self.code = code
        self.params = params
