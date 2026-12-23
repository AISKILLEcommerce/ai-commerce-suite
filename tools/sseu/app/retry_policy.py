from datetime import datetime,timezone
from email.utils import parsedate_to_datetime
import math

def retry_after(response):
    value=response.headers.get('Retry-After','')
    try:
        number=float(value)
        return max(0,number) if math.isfinite(number) else 0
    except ValueError:
        try:return max(0,(parsedate_to_datetime(value)-datetime.now(timezone.utc)).total_seconds())
        except (ValueError,TypeError,OverflowError):return 0
