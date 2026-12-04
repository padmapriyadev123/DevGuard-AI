import time, requests
TRANSIENT = (requests.ConnectionError, requests.Timeout, ConnectionError, TimeoutError)
class RetryExhausted(Exception):
    def __init__(self, last, retries): super().__init__(str(last)); self.last, self.retries = last, retries

def call(fn, *args, attempts=4, base=1.0, transient=TRANSIENT, on_retry=None, sleep=None, **kw):
    """Run fn. Transient errors are retried with delays base, 2*base, 4*base...; other (permanent)
    errors propagate immediately. The for-loop is bounded, so it can never loop forever.
    Returns (result, number_of_retries)."""
    if attempts < 1: raise ValueError('attempts must be >= 1')
    retries = 0
    for n in range(attempts):
        try:
            return fn(*args, **kw), retries
        except transient as e:
            if n == attempts - 1: raise RetryExhausted(e, retries)
            retries += 1; delay = base * 2 ** n
            if on_retry: on_retry(retries, delay, e)
            (sleep or time.sleep)(delay)   # looked up at call time so tests can patch it
