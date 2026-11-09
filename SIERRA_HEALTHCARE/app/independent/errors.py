"""Public, actionable setup errors; never expose connection or SQL details."""
from werkzeug.exceptions import ServiceUnavailable


class FactoryTransitionRequired(ServiceUnavailable):
    description = (
        'Factory history has not been transferred and verified in Sierra Life. '
        'An Administrator must finish the reviewed Factory transition before '
        'Order Requests and Confirmed Orders can open. Existing Healthcare history is retained.'
    )
